"""Núcleo de decisión y ficheros del actualizador de yt-dlp (ADR-0010 §4.2
punto 3, D-160).

Solo decide y toca el sistema de ficheros local: nada de red, subprocesos ni
planificación. Quien instala (pip), prueba y programa es otra pieza.

Disposición bajo la raíz (`/data/toolchain/ytdlp`):

    <versión>/        un entorno por versión; completo solo si tiene `.ready`
    current           enlace simbólico relativo a `<versión>`

El binario de la imagen (`/opt/toolchain/ytdlp`) es el respaldo y nunca se toca.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

#: Binario fijado en la imagen del worker (ADR-0010 §4.2 punto 1).
IMAGE_BINARY_PATH = Path("/opt/toolchain/ytdlp/bin/yt-dlp")

#: Raíz de los entornos instalados por el actualizador.
TOOLCHAIN_ROOT = Path("/data/toolchain/ytdlp")

CURRENT_LINK_NAME = "current"
READY_MARKER_NAME = ".ready"
_TEMP_LINK_NAME = "current.switching"

_VERSION_PATTERN = re.compile(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})$", re.ASCII)

VersionKey = tuple[int, int, int]


def parse_version(text: str) -> VersionKey | None:
    """`2026.8.19` y `2026.08.19` dan la misma tupla. `None` si no es `AAAA.M.D`
    (también protege de nombres con `..` o separadores de ruta)."""
    match = _VERSION_PATTERN.match(text.strip())
    if match is None:
        return None
    year, month, day = (int(part) for part in match.groups())
    return (year, month, day)


def canonical_version(text: str) -> str:
    """Forma única de una versión, usada como nombre de directorio."""
    key = parse_version(text)
    if key is None:
        raise ValueError(f"not a yt-dlp version: {text!r}")
    return f"{key[0]}.{key[1]}.{key[2]}"


class ActionKind(Enum):
    NOTHING = "nothing"
    RETIRE_CURRENT = "retire_current"
    RETIRE_YANKED = "retire_yanked"
    INSTALL = "install"


@dataclass(frozen=True)
class UpdateAction:
    kind: ActionKind
    version: str | None = None  # solo con INSTALL


def decide_actions(
    latest_stable: str, image_version: str, current_version: str | None
) -> tuple[UpdateAction, ...]:
    """Función pura. Devuelve las acciones de la pasada, en orden.

    Un `current` se retira si la imagen es más nueva (`RETIRE_CURRENT`) o si es
    más nuevo que la última estable de PyPI (`RETIRE_YANKED`): PyPI solo revoca
    una versión retirándola, y entonces `info.version` baja. Sin `current`
    activo (o recién retirado) se instala solo si la última estable es
    estrictamente más nueva que la imagen, en la misma pasada."""
    latest = _require(latest_stable)
    image = _require(image_version)
    actions: list[UpdateAction] = []
    active = image
    if current_version is not None:
        current = _require(current_version)
        if image > current:
            actions.append(UpdateAction(ActionKind.RETIRE_CURRENT))
        elif current > latest:
            actions.append(UpdateAction(ActionKind.RETIRE_YANKED))
        else:
            active = current
    if latest > active:
        actions.append(UpdateAction(ActionKind.INSTALL, canonical_version(latest_stable)))
    return tuple(actions) or (UpdateAction(ActionKind.NOTHING),)


def _require(text: str) -> VersionKey:
    key = parse_version(text)
    if key is None:
        raise ValueError(f"not a yt-dlp version: {text!r}")
    return key


logger = logging.getLogger(__name__)


def version_dir(root: Path, version: str) -> Path:
    return root / canonical_version(version)


def is_complete(root: Path, version: str) -> bool:
    return (version_dir(root, version) / READY_MARKER_NAME).is_file()


def _version_dirs(root: Path) -> list[Path]:
    """Directorios reales con nombre de versión; ignora `current`, el enlace
    temporal y cualquier otra cosa. Un enlace nunca cuenta como entorno."""
    if not root.is_dir():
        return []
    return [
        entry
        for entry in root.iterdir()
        if parse_version(entry.name) is not None
        and entry.is_dir()
        and not entry.is_symlink()
    ]


def valid_current_dir(root: Path) -> Path | None:
    """Directorio real al que apunta `current`, o `None` si no es de fiar.

    El volumen `toolchain` es escribible: quien pueda escribir ahí podría
    apuntar `current` a una ruta absoluta o a una versión inventada y ganar un
    binario que se ejecuta en cada descarga (L-1 de la auditoría). Se acepta
    solo si, ya resuelto con `realpath`, es hijo directo de la raíz resuelta,
    su nombre es una versión, tiene `.ready` y `bin/yt-dlp` no sale de él."""
    link = root / CURRENT_LINK_NAME
    if not link.is_symlink():
        return None
    resolved_root = Path(os.path.realpath(root))
    target = Path(os.path.realpath(link))
    if target.parent != resolved_root or parse_version(target.name) is None:
        return None
    if not (target / READY_MARKER_NAME).is_file():
        return None
    binary = Path(os.path.realpath(target / "bin" / "yt-dlp"))
    if binary.parent.parent != target or not binary.is_file():
        return None
    return target


def current_version(root: Path) -> str | None:
    """Versión a la que apunta `current`, o `None` si no hay enlace o no
    pasa `valid_current_dir` (un `current` no válido cuenta como ausente)."""
    target = valid_current_dir(root)
    if target is None:
        return None
    return canonical_version(target.name)


def _current_link_target_name(root: Path) -> str | None:
    """Nombre del hijo directo de la raíz al que apunta `current`, sin exigir
    que sea válido; `None` si no hay enlace o apunta fuera."""
    link = root / CURRENT_LINK_NAME
    if not link.is_symlink():
        return None
    try:
        target = Path(os.readlink(link))
    except OSError:
        return None
    absolute = target if target.is_absolute() else root / target
    if os.path.realpath(absolute.parent) != os.path.realpath(root):
        return None
    return absolute.name


def remove_incomplete(root: Path) -> list[str]:
    """Borra los directorios de versión sin `.ready` (instalaciones a medias).
    Devuelve los nombres borrados. Nunca borra el destino de `current`, sea
    válido o no (uno sin `.ready` no cuenta como actual, pero sigue apuntado)."""
    pointed = _current_link_target_name(root)
    removed: list[str] = []
    for entry in _version_dirs(root):
        if (entry / READY_MARKER_NAME).is_file() or entry.name == pointed:
            continue
        shutil.rmtree(entry)
        removed.append(entry.name)
    return sorted(removed)


def switch_to(root: Path, version: str) -> str | None:
    """Pone `current` apuntando a `version` de forma atómica y aplica la
    retención. Devuelve la versión que `current` tenía justo antes (el
    «anterior»), o `None`.

    Orden: marcar `.ready`, enlace temporal, `os.replace` sobre `current`.
    Si algo falla antes del `os.replace`, `current` queda como estaba.

    Retención: se conservan la nueva activa y la anterior, definida como el
    destino de `current` leído **antes** del `os.replace`. Se borran los demás
    entornos completos. Los incompletos no se tocan aquí (`remove_incomplete`).
    """
    name = canonical_version(version)
    target = root / name
    if not target.is_dir():
        raise FileNotFoundError(f"yt-dlp environment not installed: {target}")

    previous = current_version(root)

    (target / READY_MARKER_NAME).touch()

    temp_link = root / _TEMP_LINK_NAME
    _remove_link_or_file(temp_link)
    os.symlink(name, temp_link, target_is_directory=True)
    current_link = root / CURRENT_LINK_NAME
    try:
        _replace_link(temp_link, current_link)
    except OSError:
        _remove_link_or_file(temp_link)
        raise

    keep = {name}
    if previous is not None:
        keep.add(previous)
    for entry in _version_dirs(root):
        if entry.name not in keep and (entry / READY_MARKER_NAME).is_file():
            # El cambio ya se hizo: un fallo de limpieza no lo deshace ni se
            # propaga (el llamador borraría el entorno que ya es `current`).
            # Solo el tipo de excepción, sin rutas.
            try:
                shutil.rmtree(entry)
            except OSError as exc:
                logger.warning(
                    "ytdlp.toolchain retention cleanup failed: %s", type(exc).__name__
                )
    return previous


def _replace_link(temp_link: Path, current_link: Path) -> None:
    """`os.replace` atómico en POSIX (el worker corre en Linux). Windows no
    deja renombrar un enlace a directorio sobre otro (WinError 5): ahí, solo
    para desarrollo, se quita el viejo y se renombra, con una ventana mínima
    sin `current` -- que `_resolve_binary_path` ya trata como «usar la imagen»."""
    try:
        os.replace(temp_link, current_link)
    except PermissionError:
        if os.name != "nt":
            raise
        _remove_link_or_file(current_link)
        os.replace(temp_link, current_link)


def retire_current(root: Path) -> None:
    """Quita el enlace `current` sin borrar ningún entorno."""
    _remove_link_or_file(root / CURRENT_LINK_NAME)


def _remove_link_or_file(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        try:
            path.unlink()
        except IsADirectoryError:
            os.rmdir(path)
        except PermissionError:
            # Windows: un enlace a directorio se quita con rmdir.
            os.rmdir(path)
