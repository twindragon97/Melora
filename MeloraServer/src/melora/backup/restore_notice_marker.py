"""Aviso persistente de «frescura de la copia no probada» tras restaurar.

Cuando la restauracion importa el diario de seguridad en una instancia nueva sin poder probar que la copia es la mas
reciente, deja un fichero `restore-unproven-freshness` en el directorio de instancia. El Owner lo ve hasta que lo
descarta. El estado vive en un fichero y no en la base a proposito: la restauracion escribe con el esquema de la
copia, y una fila viajaria dentro de cada volcado, asi que restaurar una copia con el aviso pendiente lo reabriria
aunque la frescura quedara probada. El directorio de instancia no viaja en la copia.

Contenido: JSON `{"raised_at": <iso8601 con zona>, "backup_mark": <iso8601 con zona> | null}`. `backup_mark` es el
instante que la copia declara de si misma: no esta autenticado y puede faltar (`null`).

Este modulo solo escribe, lee y retira el fichero; el directorio se recibe por parametro. Todo es E/S sincrona
(`fsync` incluido): quien llame desde codigo async debe mandarlo a un hilo; no importa `asyncio` a proposito.
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from melora.platform.safe_read import NotARegularFileError, read_regular_file_capped

RESTORE_NOTICE_MARKER_NAME = "restore-unproven-freshness"

# El contenido real mide ~90 bytes; el tope solo acota lo que alguien plante con ese nombre.
_READ_LIMIT = 1024
_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)
_EXPECTED_KEYS = frozenset({"raised_at", "backup_mark"})


class RestoreNoticeState(StrEnum):
    """Estado cerrado del aviso. Ningun miembro es falsy: compara con un miembro."""

    NONE = "none"
    RAISED = "raised"
    UNVERIFIABLE = "unverifiable"  # hay algo con ese nombre que no se pudo leer o interpretar


@dataclass(frozen=True)
class RestoreNotice:
    """Lo leido del aviso. `raised_at` y `backup_mark` solo tienen valor en `RAISED` (y `backup_mark` puede ser
    `None` tambien ahi); ambas fechas llevan zona UTC."""

    state: RestoreNoticeState
    raised_at: datetime | None = None
    backup_mark: datetime | None = None


def _fsync_directory(directory: Path) -> None:
    """`fsync` del directorio para que el nombre recien creado sobreviva a un corte. Windows no permite abrir un
    directorio con `os.open` y alli se omite."""
    if os.name == "nt":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def raise_restore_notice(instance_directory: Path, raised_at: datetime, backup_mark: datetime | None) -> None:
    """Escribe el aviso, sobrescribiendo uno anterior (importa la ultima restauracion). Atomica (temporal +
    `os.replace`), 0600, con `fsync` del fichero y del directorio. Un fallo de E/S sale tal cual: quien llame decide.
    Las fechas deben llevar zona horaria (`ValueError` si no)."""
    if raised_at.tzinfo is None:
        raise ValueError("raised_at debe llevar zona horaria")
    if backup_mark is not None and backup_mark.tzinfo is None:
        raise ValueError("backup_mark debe llevar zona horaria")
    payload = {
        "raised_at": raised_at.astimezone(UTC).isoformat(),
        "backup_mark": backup_mark.astimezone(UTC).isoformat() if backup_mark is not None else None,
    }
    marker = instance_directory / RESTORE_NOTICE_MARKER_NAME
    temporary = marker.with_name(f".{marker.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(json.dumps(payload).encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, marker)
    finally:
        temporary.unlink(missing_ok=True)
    _fsync_directory(instance_directory)


def _parse_instant(value: object) -> datetime:
    """Fecha ISO con zona, en UTC. Lanza `ValueError` si no lo es. La conversion a UTC va dentro del mismo `try` que el
    parseo: una fecha en el limite del rango desborda con `OverflowError`, que no es `ValueError`."""
    if not isinstance(value, str):
        raise ValueError("no es una cadena")
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError("sin zona horaria")
        return parsed.astimezone(UTC)
    except OverflowError as error:
        raise ValueError("fecha fuera de rango") from error


def _interpret(raw: bytes) -> RestoreNotice:
    try:
        decoded = json.loads(raw.decode("utf-8"))
        if not isinstance(decoded, dict) or decoded.keys() != _EXPECTED_KEYS:
            raise ValueError("forma inesperada")
        raised_at = _parse_instant(decoded["raised_at"])
        backup_mark = None if decoded["backup_mark"] is None else _parse_instant(decoded["backup_mark"])
    except ValueError:  # incluye JSONDecodeError y UnicodeDecodeError
        return RestoreNotice(RestoreNoticeState.UNVERIFIABLE)
    return RestoreNotice(RestoreNoticeState.RAISED, raised_at, backup_mark)


def read_restore_notice(instance_directory: Path) -> RestoreNotice:
    """Lee el aviso. Nunca lanza por el contenido ni por no poder leerlo: lo que hay con ese nombre y no se puede
    interpretar (permiso, no es fichero corriente, enlace, demasiado grande, JSON ajeno, fechas sin zona, claves de
    mas o de menos) es `UNVERIFIABLE`, que es distinto de «no hay aviso»: callar un aviso que existe seria mentir."""
    try:
        raw = read_regular_file_capped(instance_directory / RESTORE_NOTICE_MARKER_NAME, _READ_LIMIT)
    except (NotARegularFileError, OSError):
        return RestoreNotice(RestoreNoticeState.UNVERIFIABLE)
    if raw is None:
        return RestoreNotice(RestoreNoticeState.NONE)
    if len(raw) > _READ_LIMIT:
        return RestoreNotice(RestoreNoticeState.UNVERIFIABLE)
    return _interpret(raw)


def withdraw_restore_notice(instance_directory: Path) -> bool:
    """Borra el aviso. `True` si existia, `False` si no. No sigue enlaces: si el nombre es un enlace se borra el
    enlace. Los demas errores de E/S salen tal cual: salir con exito dejando el aviso puesto seria mentir."""
    try:
        (instance_directory / RESTORE_NOTICE_MARKER_NAME).unlink()
    except FileNotFoundError:
        return False
    return True
