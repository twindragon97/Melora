"""Comprobación de acceso a las carpetas de datos al arrancar.

Una carpeta del anfitrión montada con otro propietario no falla al montarse: el proceso arranca
«sano» y el primer `Permission denied` llega mucho después, al escribir. Estas funciones lo
adelantan al arranque y dicen cómo arreglarlo.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from melora.platform.errors import MeloraError

_PROBE_PREFIX = ".melora-access-check-"
_PROBE_MODE = 0o600

#: Resultado de la comprobación de `/backups` en este proceso: `None` si está bien o no se ha
#: comprobado, o el mensaje completo del fallo. Lo lee quien muestre el estado de las copias.
_backup_volume_warning: str | None = None


class StorageAccessError(MeloraError):
    """Una carpeta de datos no es accesible con el usuario efectivo del proceso."""


def check_readable_dir(path: Path) -> None:
    """Lanza `StorageAccessError` si `path` no existe o no se puede listar."""
    try:
        os.listdir(path)
    except OSError as exc:
        raise StorageAccessError(_describe_failure(path, "leer", exc)) from exc


def check_writable_dir(path: Path) -> None:
    """Lanza `StorageAccessError` si no se puede crear y borrar un fichero en la raíz de `path`."""
    probe = Path(path) / f"{_PROBE_PREFIX}{uuid.uuid4().hex}"
    try:
        descriptor = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, _PROBE_MODE)
        os.close(descriptor)
        os.unlink(probe)
    except OSError as exc:
        raise StorageAccessError(_describe_failure(path, "escribir en", exc)) from exc


def set_backup_volume_warning(message: str | None) -> None:
    global _backup_volume_warning
    _backup_volume_warning = message


def backup_volume_warning() -> str | None:
    return _backup_volume_warning


def _effective_ids() -> tuple[int, int]:
    # Windows no tiene uid/gid; -1 deja claro que el dato no existe en vez de inventarlo.
    geteuid = getattr(os, "geteuid", None)
    getegid = getattr(os, "getegid", None)
    return (geteuid() if geteuid else -1, getegid() if getegid else -1)


def _describe_failure(path: Path, action: str, cause: OSError) -> str:
    effective_uid, effective_gid = _effective_ids()
    try:
        status = os.stat(path)
    except OSError:
        owner_text = "no existe"
        fix = (
            f"Crea la carpeta del anfitrión montada en {path} y dale al usuario efectivo "
            f"({effective_uid}:{effective_gid}) acceso con: chown {effective_uid}:{effective_gid} "
            f"<carpeta del anfitrión montada en {path}>"
        )
    else:
        owner_text = f"propietario {status.st_uid}:{status.st_gid}, modo {status.st_mode & 0o7777:04o}"
        chown_fix = f"chown {effective_uid}:{effective_gid} <carpeta del anfitrión montada en {path}>"
        # El entrypoint rechaza PUID/PGID 0, así que con un dueño root sólo sirve el chown.
        if status.st_uid == 0 or status.st_gid == 0:
            fix = f"Arreglo, en el anfitrión: {chown_fix}"
        else:
            fix = (
                f"Opción 1, en el compose: PUID={status.st_uid} PGID={status.st_gid}. "
                f"Opción 2, en el anfitrión: {chown_fix}"
            )
    return (
        f"No se puede {action} {path} ({cause.strerror or type(cause).__name__}). "
        f"La carpeta: {owner_text}. Usuario efectivo del proceso: {effective_uid}:{effective_gid}. "
        f"{fix}"
    )
