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
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from melora.backup.database_dump import BackupError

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
    files: int
    bytes: int
    vanished: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CopiedFiles:
    media: CopiedSet
    artwork: CopiedSet
    avatars: CopiedSet


_EMPTY = CopiedSet(files=0, bytes=0, vanished=())


def _open_source(path: Path) -> int:
    return os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))


def _make_directories(base: Path, relative_parts: tuple[str, ...]) -> Path:
    """Crea cada nivel con modo explícito: `parents=True` dejaría 0755 los intermedios."""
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


def _copy_tree(
    *,
    source_root: Path,
    target_root: Path,
    should_include_file: Callable[[str], bool],
    pruned_top_level_directories: frozenset[str],
    should_stop: Callable[[], bool],
    is_source_required: bool = True,
) -> tuple[CopiedSet, bool]:
    """Copia un conjunto. Devuelve (recuento, se_pidió_parar)."""
    if not source_root.is_dir() and is_source_required:
        raise BackupError(
            f"el directorio de origen {source_root} no existe o no es un directorio: "
            "la copia no puede continuar sin él"
        )
    _make_directories(target_root.parent, (target_root.name,))
    if not source_root.is_dir():
        return _EMPTY, False

    def fail_walk(error: OSError) -> None:
        raise BackupError(f"no se pudo recorrer {error.filename}") from error

    copied_files = 0
    copied_bytes = 0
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
                    CopiedSet(copied_files, copied_bytes, tuple(vanished)),
                    True,
                )
            source = directory / file_name
            relative_parts = (*relative_directory.parts, file_name)
            target_directory = _make_directories(target_root, relative_directory.parts)
            copied = _copy_one(source, target_directory / file_name)
            if copied is None:
                vanished.append("/".join(relative_parts))
                continue
            copied_files += 1
            copied_bytes += copied

    return CopiedSet(copied_files, copied_bytes, tuple(vanished)), False


def copy_backup_files(
    *,
    media_root: Path,
    artwork_root: Path,
    destination: Path,
    should_stop: Callable[[], bool] = lambda: False,
) -> CopiedFiles:
    """Copia media, artwork y avatars a `destination` y devuelve el recuento por conjunto.

    Si `should_stop()` devuelve True antes de un fichero, deja de copiar y
    devuelve lo copiado hasta ahí, sin lanzar.
    """
    media, stopped = _copy_tree(
        source_root=media_root,
        target_root=destination / "media",
        should_include_file=lambda name: True,
        pruned_top_level_directories=frozenset(),
        should_stop=should_stop,
    )
    if stopped:
        return CopiedFiles(media=media, artwork=_EMPTY, avatars=_EMPTY)

    artwork, stopped = _copy_tree(
        source_root=artwork_root,
        target_root=destination / "artwork",
        should_include_file=lambda name: name.startswith(ARTWORK_FILE_PREFIX),
        pruned_top_level_directories=frozenset({ARTWORK_TEMP_DIRECTORY, AVATARS_DIRECTORY}),
        should_stop=should_stop,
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
