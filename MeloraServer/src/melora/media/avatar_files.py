"""Ficheros de los avatares en disco (m24a-users §2.3, B8).

Viven en `<raíz de carátulas>/avatars/<file_key>`. La ruta se compone **sólo** con un `file_key` validado
(`is_valid_avatar_file_key`) y esa validación se repite en cada función: escribir, leer, borrar y barrer. Un
`file_key` con `..`, separadores o mayúsculas no llega nunca a una ruta.

La escritura es atómica: temporal con nombre aleatorio **dentro de `avatars/`** (mismo sistema de ficheros,
abierto con `O_EXCL`) y `os.replace`. Un proceso muerto a mitad deja un `.tmp-*` que el barrido recoge.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Final

from melora.media.avatar_key import is_valid_avatar_file_key

AVATARS_DIRECTORY_NAME: Final = "avatars"
TEMP_FILE_PREFIX: Final = ".tmp-"

_FILE_MODE: Final = 0o640
# `O_BINARY` sólo existe en Windows (desarrollo); `O_NOFOLLOW` no lo hay en todas partes.
_TEMP_OPEN_FLAGS: Final = (
    os.O_WRONLY
    | os.O_CREAT
    | os.O_EXCL
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)


class InvalidAvatarKeyError(ValueError):
    """El `file_key` no tiene el formato esperado; no se construye ninguna ruta."""


def avatars_directory(artwork_root: Path) -> Path:
    return artwork_root / AVATARS_DIRECTORY_NAME


def avatar_path(artwork_root: Path, file_key: str) -> Path:
    if not is_valid_avatar_file_key(file_key):
        raise InvalidAvatarKeyError("file_key de avatar no válido")
    return avatars_directory(artwork_root) / file_key


def write_avatar_file(artwork_root: Path, file_key: str, content: bytes) -> Path:
    destination = avatar_path(artwork_root, file_key)
    directory = destination.parent
    directory.mkdir(parents=True, exist_ok=True)
    temp_path = directory / f"{TEMP_FILE_PREFIX}{secrets.token_hex(16)}"
    file_descriptor = os.open(temp_path, _TEMP_OPEN_FLAGS, _FILE_MODE)
    try:
        with os.fdopen(file_descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, destination)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return destination


def read_avatar_file(artwork_root: Path, file_key: str) -> bytes:
    """Lanza `FileNotFoundError` si el fichero no existe."""
    return avatar_path(artwork_root, file_key).read_bytes()


def delete_avatar_file(artwork_root: Path, file_key: str) -> None:
    avatar_path(artwork_root, file_key).unlink(missing_ok=True)


def list_old_avatar_entries(artwork_root: Path, cutoff_epoch_seconds: float) -> tuple[list[str], list[str]]:
    """`(claves, temporales)`: los ficheros de `avatars/` modificados antes de `cutoff`.

    Sólo devuelve nombres con forma de `file_key` o de temporal propio; cualquier otra cosa no es nuestra y
    no se toca. Los jóvenes quedan fuera: pueden ser una subida en vuelo.
    """
    directory = avatars_directory(artwork_root)
    if not directory.is_dir():
        return [], []
    keys: list[str] = []
    temporaries: list[str] = []
    for entry in directory.iterdir():
        is_key = is_valid_avatar_file_key(entry.name)
        is_temporary = entry.name.startswith(TEMP_FILE_PREFIX)
        if not (is_key or is_temporary) or entry.is_dir():
            continue
        try:
            if entry.lstat().st_mtime >= cutoff_epoch_seconds:
                continue
        except FileNotFoundError:
            continue
        (keys if is_key else temporaries).append(entry.name)
    return keys, temporaries


def delete_temporary_avatar_file(artwork_root: Path, name: str) -> None:
    """Borra un temporal propio. `name` debe empezar por el prefijo y no llevar separadores."""
    if not name.startswith(TEMP_FILE_PREFIX) or Path(name).name != name:
        raise InvalidAvatarKeyError("nombre de temporal de avatar no válido")
    (avatars_directory(artwork_root) / name).unlink(missing_ok=True)
