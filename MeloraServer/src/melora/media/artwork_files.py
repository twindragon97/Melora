"""Ficheros de los originales de carátula en disco (m27-artwork §1.5, L5).

Los originales viven en `<raíz>/<h[0:2]>/<h>/original.<ext>` (ADR-0007 §4), con `h` el
SHA-256 en hexadecimal minúscula. La ruta se construye **sólo** con un hash validado y
una extensión de la lista cerrada: ni una ni otro pueden traer `..`, separadores ni
nada que no sea hexadecimal o una de las tres extensiones.

Un original se escribe primero en un temporal **del mismo sistema de ficheros** (el
directorio `.tmp` de la raíz de carátulas), con nombre aleatorio y abierto con
`O_EXCL`, y se publica con un renombrado atómico. Al arrancar se barren los temporales
que dejó un proceso muerto.
"""

from __future__ import annotations

import filecmp
import os
import re
import secrets
from pathlib import Path
from typing import Final

from melora.media.artwork_profiles import ARTWORK_PROFILE_NAMES

TEMP_DIRECTORY_NAME: Final = ".tmp"
TEMP_FILE_PREFIX: Final = ".tmp-"
ARTWORK_DIRECTORY_NAME: Final = "artwork"

_CONTENT_HASH_PATTERN: Final = re.compile(r"[0-9a-f]{64}")
ORIGINAL_EXTENSIONS: Final = ("jpg", "png", "webp")
_ALLOWED_EXTENSIONS: Final = frozenset(ORIGINAL_EXTENSIONS)
_TEMP_FILE_MODE: Final = 0o640
# `O_BINARY` sólo existe en Windows (desarrollo); `O_NOFOLLOW` no lo hay en todas partes.
_TEMP_OPEN_FLAGS: Final = (
    os.O_WRONLY
    | os.O_CREAT
    | os.O_EXCL
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)


class InvalidArtworkPathError(ValueError):
    """El hash o la extensión no son los esperados; no se construye ninguna ruta."""


def artwork_root(media_root: Path) -> Path:
    return media_root / ARTWORK_DIRECTORY_NAME


def original_path(root: Path, content_hash: str, extension: str) -> Path:
    # `fullmatch` y no `match` con `$`: `$` acepta un salto de línea al final.
    if _CONTENT_HASH_PATTERN.fullmatch(content_hash) is None:
        raise InvalidArtworkPathError("content_hash no es un SHA-256 hexadecimal en minúscula")
    if extension not in _ALLOWED_EXTENSIONS:
        raise InvalidArtworkPathError("extensión de original no permitida")
    return root / content_hash[:2] / content_hash / f"original.{extension}"


def derivative_path(root: Path, content_hash: str, profile: str) -> Path:
    """`<h[0:2]>/<h>/<perfil>.webp` (ADR-0007 §4). Los derivados son desechables."""
    if _CONTENT_HASH_PATTERN.fullmatch(content_hash) is None:
        raise InvalidArtworkPathError("content_hash no es un SHA-256 hexadecimal en minúscula")
    if profile not in ARTWORK_PROFILE_NAMES:
        raise InvalidArtworkPathError("perfil de derivado desconocido")
    return root / content_hash[:2] / content_hash / f"{profile}.webp"


def write_temp_file(root: Path, content: bytes) -> Path:
    """Escribe `content` en un temporal nuevo y lo deja en disco. El nombre es aleatorio
    y `O_EXCL` hace fallar, en vez de pisar, un nombre que ya exista."""
    temp_directory = root / TEMP_DIRECTORY_NAME
    temp_directory.mkdir(parents=True, exist_ok=True)
    temp_path = temp_directory / f"{TEMP_FILE_PREFIX}{secrets.token_hex(16)}"
    file_descriptor = os.open(temp_path, _TEMP_OPEN_FLAGS, _TEMP_FILE_MODE)
    try:
        with os.fdopen(file_descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return temp_path


def publish_temp_file(temp_path: Path, destination: Path) -> bool:
    """Renombra el temporal a su destino. Devuelve `False` si el destino ya existía **y es
    idéntico**, y entonces descarta el temporal.

    Un destino que existe pero difiere (truncado, o dejado a medias por una carrera con el
    janitor, M27 R-M1) se sustituye con el renombrado atómico: no se da por bueno sólo
    porque exista.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    if _destination_matches(temp_path, destination):
        temp_path.unlink(missing_ok=True)
        return False
    os.replace(temp_path, destination)
    return True


def _destination_matches(temp_path: Path, destination: Path) -> bool:
    """`True` si el destino existe y es idéntico al temporal. Si el janitor lo borra entre
    la comprobación y la comparación cuenta como ausente (M27 H3), no como error."""
    if not destination.is_file():
        return False
    try:
        return filecmp.cmp(temp_path, destination, shallow=False)
    except FileNotFoundError:
        return False


def sweep_orphan_temp_files(root: Path) -> int:
    """Borra los temporales huérfanos y devuelve cuántos. Sólo toca `.tmp/.tmp-*`."""
    temp_directory = root / TEMP_DIRECTORY_NAME
    if not temp_directory.is_dir():
        return 0
    removed = 0
    for entry in temp_directory.iterdir():
        if entry.name.startswith(TEMP_FILE_PREFIX) and (entry.is_file() or entry.is_symlink()):
            entry.unlink(missing_ok=True)
            removed += 1
    return removed
