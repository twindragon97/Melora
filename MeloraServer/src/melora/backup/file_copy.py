"""Copia sincrónica de los ficheros de una copia de seguridad (M25 P2c).

Copia tres conjuntos desde los volúmenes al directorio `.partial`: `media`,
`artwork` (sólo `original.*`, sin `avatars/`) y `avatars` (su propio
directorio de primer nivel, no anidado bajo `artwork/`).

Decisiones de seguridad que esta pieza fija:

- Los modos se ponen a mano: `shutil.copy`/`copy2`/`copytree` arrastran el
  modo del origen (0644/0755) y `mkdir(parents=True, mode=...)` sólo aplica el
  modo al último componente. Cada fichero nace 0600 y cada directorio 0700,
  creado nivel a nivel.
- Un enlace simbólico en cualquiera de los árboles es un error: podría apuntar
  fuera del árbol y arrastrar ficheros del anfitrión a una copia que sale de la
  máquina. Melora nunca los crea, así que uno presente lo puso alguien.
- Un fichero que desaparece entre el volcado y la copia se tolera y se anota;
  cualquier otro error de E/S falla.

Enlazado (M25 P7, D-391): con `link_from` (la última copia buena), un fichero de
`media` o `artwork` cuya ruta relativa ya existe allí se enlaza (enlace duro) en
vez de duplicarse. La identidad es la ruta, porque el almacén está direccionado
por contenido (la ruta contiene el hash); no se relee ningún fichero, sólo se
comparan los tamaños con dos `stat` (un fichero truncado no se hereda).
`avatars` nunca se enlaza: su regla de identidad no está fijada. Si el enlace
falla (EPERM, ENOTSUP, EXDEV...) ese fichero se copia de verdad.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from melora.backup.errors import BackupError

logger = logging.getLogger(__name__)

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600
COPY_CHUNK_BYTES = 1024 * 1024

# Prefijo de los temporales de publicación atómica (acquisition/publication.py,
# media/artwork_files.py, media/avatar_files.py). Un proceso muerto los deja
# huérfanos y no deben entrar en la copia.
TEMP_FILE_PREFIX = ".tmp-"
ARTWORK_TEMP_DIRECTORY = ".tmp"
AVATARS_DIRECTORY = "avatars"
ARTWORK_FILE_PREFIX = "original."


@dataclass(frozen=True, slots=True)
class CopiedSet:
    """`files` y `bytes` cuentan TODO lo presente en la copia, enlazado o copiado."""

    files: int
    bytes: int
    vanished: tuple[str, ...]
    linked_files: int = 0
    linked_bytes: int = 0


@dataclass(frozen=True, slots=True)
class CopiedFiles:
    media: CopiedSet
    artwork: CopiedSet
    avatars: CopiedSet


_EMPTY = CopiedSet(files=0, bytes=0, vanished=())


def _open_source(path: Path) -> int:
    return os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))


def make_directories(base: Path, relative_parts: tuple[str, ...]) -> Path:
    """Crea cada nivel con modo explícito: `parents=True` dejaría 0755 los intermedios.

    **Exige que `base` ya exista**: no se crea aquí a propósito. Los dos `base` reales (`/data/media` y
    `/data/artwork`) son puntos de montaje de volumen, así que existen siempre, y fijarles el modo desde aquí
    pisaría los permisos que decide el despliegue. Si `base` no existe, el primer nivel falla con `ENOENT` y la
    copia o la restauración se detienen con el nombre del directorio en el error.
    """
    current = base
    for part in relative_parts:
        current = current / part
        try:
            os.mkdir(current, DIRECTORY_MODE)
        except FileExistsError:
            continue
        except OSError as error:
            raise BackupError(f"no se pudo crear el directorio {current}") from error
    return current


def _reject_symlinks(directory: Path, names: list[str]) -> None:
    for name in names:
        candidate = directory / name
        if candidate.is_symlink():
            raise BackupError(f"enlace simbólico en el árbol a copiar: {candidate}")


def _copy_one(source: Path, target: Path) -> int | None:
    """Copia un fichero; devuelve los bytes, o None si desapareció."""
    try:
        source_descriptor = _open_source(source)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise BackupError(f"no se pudo abrir {source}") from error

    try:
        with os.fdopen(source_descriptor, "rb") as source_file:
            try:
                target_descriptor = os.open(
                    target,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                    FILE_MODE,
                )
            except OSError as error:
                raise BackupError(f"no se pudo crear {target}") from error
            with os.fdopen(target_descriptor, "wb") as target_file:
                shutil.copyfileobj(source_file, target_file, COPY_CHUNK_BYTES)
                return target_file.tell()
    except BackupError:
        raise
    except OSError as error:
        raise BackupError(f"no se pudo copiar {source}") from error


@dataclass(slots=True)
class _LinkFallbacks:
    """Cuenta los enlaces que fallaron, para registrarlo una vez y no por fichero.

    Guarda la CLASE del primer error y su errno, nunca el error: el texto de un
    `OSError` de `os.link` lleva las dos rutas completas (raíz de copias,
    `instance_id`, `storage_ref`) y no deben llegar al log.
    """

    count: int = 0
    first_error_class: str | None = field(default=None)
    first_errno: int | None = field(default=None)

    def record(self, error: OSError) -> None:
        self.count += 1
        if self.first_error_class is None:
            self.first_error_class = type(error).__name__
            self.first_errno = error.errno


def _has_group_or_other_bits(mode: int) -> bool:
    # En Windows `st_mode` no expresa permisos de grupo/otros (todo sale 0666/0444).
    return os.name != "nt" and bool(stat.S_IMODE(mode) & 0o077)


def _previous_file_size(previous_root: Path, relative_parts: tuple[str, ...]) -> int | None:
    """Tamaño del fichero enlazable de la copia anterior, o None si no hay que enlazarlo.

    Ningún componente desde `previous_root` puede ser un enlace simbólico: `os.link`
    sigue enlaces y un directorio intermedio simbólico traería a la copia nueva un
    fichero de fuera del árbol. Y un fichero con bits de grupo/otros no se enlaza:
    el modo se heredaría para siempre y no podemos corregirlo (ver `_link_one`).
    """
    current = previous_root
    try:
        if current.is_symlink():
            return None
        for part in relative_parts:
            current = current / part
            if current.is_symlink():
                return None
        status = current.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(status.st_mode) or _has_group_or_other_bits(status.st_mode):
        return None
    return status.st_size


def _link_one(
    source: Path,
    previous_root: Path,
    relative_parts: tuple[str, ...],
    target: Path,
    fallbacks: _LinkFallbacks,
) -> int | None:
    """Enlaza `target` al fichero de la copia anterior; devuelve sus bytes o None si hay que copiar.

    Sin `chmod` a propósito: un enlace duro comparte inodo con el fichero de la
    copia anterior, así que cambiar su modo cambiaría también el de la copia ya
    hecha. Por eso sólo se enlaza un fichero que ya es 0600 (sin bits de grupo/otros).

    Autorreparación: enlazar ya no relee el almacén vivo, así que un fichero
    truncado en una copia se heredaría para siempre. Se comparan los tamaños del
    origen vivo y del fichero anterior (dos `stat`, cero lecturas); si difieren,
    se copia de verdad.
    """
    previous_size = _previous_file_size(previous_root, relative_parts)
    if previous_size is None:
        return None
    try:
        source_size = source.stat().st_size
    except OSError:
        # Desaparecido o ilegible: que lo trate la copia real, que sabe anotarlo.
        return None
    if source_size != previous_size:
        return None
    try:
        os.link(previous_root.joinpath(*relative_parts), target)
    except OSError as error:
        fallbacks.record(error)
        return None
    return previous_size


def _copy_tree(
    *,
    source_root: Path,
    target_root: Path,
    should_include_file: Callable[[str], bool],
    pruned_top_level_directories: frozenset[str],
    should_stop: Callable[[], bool],
    is_source_required: bool = True,
    link_root: Path | None = None,
    fallbacks: _LinkFallbacks | None = None,
) -> tuple[CopiedSet, bool]:
    """Copia un conjunto. Devuelve (recuento, se_pidió_parar)."""
    if not source_root.is_dir() and is_source_required:
        raise BackupError(
            f"el directorio de origen {source_root} no existe o no es un directorio: "
            "la copia no puede continuar sin él"
        )
    make_directories(target_root.parent, (target_root.name,))
    if not source_root.is_dir():
        return _EMPTY, False

    def fail_walk(error: OSError) -> None:
        raise BackupError(f"no se pudo recorrer {error.filename}") from error

    copied_files = 0
    copied_bytes = 0
    linked_files = 0
    linked_bytes = 0
    vanished: list[str] = []

    for directory_name, directory_names, file_names in os.walk(
        source_root, followlinks=False, onerror=fail_walk
    ):
        directory = Path(directory_name)
        _reject_symlinks(directory, directory_names + file_names)

        relative_directory = directory.relative_to(source_root)
        if directory == source_root:
            directory_names[:] = [
                name for name in directory_names if name not in pruned_top_level_directories
            ]
        directory_names.sort()

        for file_name in sorted(file_names):
            if file_name.startswith(TEMP_FILE_PREFIX) or not should_include_file(file_name):
                continue
            if should_stop():
                return (
                    CopiedSet(copied_files, copied_bytes, tuple(vanished), linked_files, linked_bytes),
                    True,
                )
            source = directory / file_name
            relative_parts = (*relative_directory.parts, file_name)
            target_directory = make_directories(target_root, relative_directory.parts)
            target = target_directory / file_name
            if link_root is not None and fallbacks is not None:
                linked = _link_one(source, link_root, relative_parts, target, fallbacks)
                if linked is not None:
                    copied_files += 1
                    copied_bytes += linked
                    linked_files += 1
                    linked_bytes += linked
                    continue
            copied = _copy_one(source, target)
            if copied is None:
                vanished.append("/".join(relative_parts))
                continue
            copied_files += 1
            copied_bytes += copied

    return CopiedSet(copied_files, copied_bytes, tuple(vanished), linked_files, linked_bytes), False


def copy_backup_files(
    *,
    media_root: Path,
    artwork_root: Path,
    destination: Path,
    should_stop: Callable[[], bool] = lambda: False,
    link_from: Path | None = None,
) -> CopiedFiles:
    """Copia media, artwork y avatars a `destination` y devuelve el recuento por conjunto.

    Si `should_stop()` devuelve True antes de un fichero, deja de copiar y
    devuelve lo copiado hasta ahí, sin lanzar.

    `link_from` es el directorio de la copia anterior (misma estructura interna
    que `destination`); sin él, todo se copia.
    """
    fallbacks = _LinkFallbacks()
    try:
        return _copy_all(media_root, artwork_root, destination, should_stop, link_from, fallbacks)
    finally:
        if fallbacks.count:
            logger.warning(
                "el enlace duro no funcionó para %d fichero(s) y se copiaron de verdad "
                "(primer error: %s, errno %s)",
                fallbacks.count,
                fallbacks.first_error_class,
                fallbacks.first_errno,
            )


def _copy_all(
    media_root: Path,
    artwork_root: Path,
    destination: Path,
    should_stop: Callable[[], bool],
    link_from: Path | None,
    fallbacks: _LinkFallbacks,
) -> CopiedFiles:
    media, stopped = _copy_tree(
        source_root=media_root,
        target_root=destination / "media",
        should_include_file=lambda name: True,
        pruned_top_level_directories=frozenset(),
        should_stop=should_stop,
        link_root=link_from / "media" if link_from is not None else None,
        fallbacks=fallbacks,
    )
    if stopped:
        return CopiedFiles(media=media, artwork=_EMPTY, avatars=_EMPTY)

    artwork, stopped = _copy_tree(
        source_root=artwork_root,
        target_root=destination / "artwork",
        should_include_file=lambda name: name.startswith(ARTWORK_FILE_PREFIX),
        pruned_top_level_directories=frozenset({ARTWORK_TEMP_DIRECTORY, AVATARS_DIRECTORY}),
        should_stop=should_stop,
        link_root=link_from / "artwork" if link_from is not None else None,
        fallbacks=fallbacks,
    )
    if stopped:
        return CopiedFiles(media=media, artwork=artwork, avatars=_EMPTY)

    # Asimetría: media y artwork son volúmenes montados, y su ausencia es un fallo de
    # despliegue; avatars es un subdirectorio que nace con el primer avatar.
    avatars, _ = _copy_tree(
        source_root=artwork_root / AVATARS_DIRECTORY,
        target_root=destination / "avatars",
        should_include_file=lambda name: True,
        pruned_top_level_directories=frozenset(),
        should_stop=should_stop,
        is_source_required=False,
    )
    return CopiedFiles(media=media, artwork=artwork, avatars=avatars)
