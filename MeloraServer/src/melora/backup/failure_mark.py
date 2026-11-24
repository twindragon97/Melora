"""Marca persistente de intento de copia (`backup-attempt`) y el estado de salud de las copias que se deriva de ella.

`m25-p7-plan.md` §4 quater. La marca es un instante UTC `T` que la pasada escribe **dentro de la clave 15, justo antes
de `create_backup`**. Una copia buena posterior a `T` la resuelve; si no llega ninguna y la clave esta libre, el
ultimo intento fallo. Vive en el directorio de instancia, junto a las demas marcas, y no lleva `user_id` ni secretos.

Este modulo solo ofrece piezas: escribir y leer la marca, una funcion PURA que decide el estado
(`decide_backup_health`) y una que hace las lecturas de disco (`read_backup_health`). Quien sabe si la clave 15 esta
tomada (`lock_held`) y si hay contrasena de copia (`configured`) lo inyecta: este modulo no consulta la base ni la
configuracion.

Toda la E/S es sincrona (`fsync` incluido). Quien llame desde codigo async debe mandarla a un hilo
(`asyncio.to_thread`); este modulo no importa `asyncio` a proposito.
"""

from __future__ import annotations

import os
import secrets
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from melora.backup.database_dump import TIMESTAMP_FORMAT
from melora.backup.retention import FUTURE_CLOCK_SLACK, MANIFEST_NAME_TOLERANCE, latest_good_backup

ATTEMPT_MARK_NAME = "backup-attempt"

_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)


class UnreadableAttemptMarkError(Exception):
    """La marca existe pero no se puede leer o interpretar (E/S, codificacion, fecha invalida o sin zona).

    No se devuelve `None`: eso diria «nunca hubo intento» y un fallo ilegible acabaria como `ok` o `never_run` en
    silencio. El llamador lo traduce a `mark_unreadable`. El mensaje es un texto fijo, sin contenido de la marca.
    """


class BackupHealthState(StrEnum):
    not_configured = "not_configured"
    never_run = "never_run"
    in_progress = "in_progress"
    failed = "failed"
    ok = "ok"
    mark_unreadable = "mark_unreadable"
    mark_in_future = "mark_in_future"


def _fsync_directory(directory: Path) -> None:
    """`fsync` del directorio, para que la entrada recien creada sobreviva a un corte. Windows no permite abrir un
    directorio con `os.open`, y alli NTFS no ofrece esta garantia: se omite."""
    if os.name == "nt":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _remove_temporary(temporary: Path) -> None:
    """Limpia el temporal sin propagar: si queda, es un fichero oculto de mas, y no debe tapar el error real que
    ya esta saliendo (en Windows un bloqueo sobre el temporal rompe `replace` y `unlink` a la vez)."""
    try:
        temporary.unlink(missing_ok=True)
    except OSError:
        pass


def write_attempt_mark(instance_directory: Path, *, now: datetime | None = None) -> None:
    """Escribe el instante del intento, SOBRESCRIBIENDO el anterior (importa el ultimo). Atomica (temporal +
    `os.replace`), 0600, con `fsync` del fichero y del directorio.

    NO es tolerante: si falla, la excepcion sale. Es lo correcto porque sin marca escrita no se puede garantizar que
    un fallo posterior se vea. Pero eso obliga al llamador: debe decidir que hacer sin que el fallo de la marca
    enmascare el error real de la pasada ni convierta una copia buena en fallida (defecto ya corregido dos veces en
    este proyecto)."""
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        raise ValueError("now debe llevar zona horaria")
    mark = instance_directory / ATTEMPT_MARK_NAME
    temporary = mark.with_name(f".{mark.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(f"{moment.astimezone(UTC).isoformat()}\n".encode())
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, mark)
    finally:
        _remove_temporary(temporary)
    _fsync_directory(instance_directory)


def read_attempt_mark(instance_directory: Path) -> datetime | None:
    """Instante UTC (con zona) del ultimo intento, o `None` si no hay marca. Si existe y no se puede leer o
    interpretar, o es naive, lanza `UnreadableAttemptMarkError`: nunca se degrada un ilegible a `None`."""
    mark = instance_directory / ATTEMPT_MARK_NAME
    try:
        raw = mark.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise UnreadableAttemptMarkError("la marca de intento de copia no se pudo leer") from error
    try:
        parsed = datetime.fromisoformat(raw.decode("utf-8").strip())
    except ValueError as error:  # UnicodeDecodeError es ValueError
        raise UnreadableAttemptMarkError("la marca de intento de copia no es una fecha valida") from error
    if parsed.tzinfo is None:
        raise UnreadableAttemptMarkError("la marca de intento de copia no lleva zona horaria")
    return parsed.astimezone(UTC)


def decide_backup_health(
    *,
    configured: bool,
    mark: datetime | None,
    mark_unreadable: bool,
    lock_held: bool,
    latest_good_at: datetime | None,
    now: datetime,
) -> BackupHealthState:
    """Estado de salud a partir de lecturas ya hechas. Pura: no toca disco ni base.

    Precedencia, y por que:

    1. `not_configured`: sin contrasena no ha corrido nada ni puede correr; cualquier otra lectura carece de sentido.
    2. `mark_unreadable`: no se sabe cuando fue el intento, asi que ni `ok` ni `failed` son honestos. Va antes que
       `in_progress` porque una pasada en curso reescribira la marca, pero hasta entonces no hay que afirmar nada.
    3. Sin marca: una copia buena es `ok` (copias anteriores a este despliegue); ninguna es `never_run`.
    4. `mark_in_future`: antes de la resolucion, porque un reloj adelantado no puede fabricar un `ok` eterno.
    5. Resuelta (`latest_good_at >= mark - MANIFEST_NAME_TOLERANCE`): `ok`, aunque la clave este tomada; la copia
       buena ya existe y la pasada en curso, si la hay, es la siguiente.
    6. `in_progress`: marca sin resolver y clave tomada; una espera nunca se parece a un fallo.
    7. `failed`: marca sin resolver y clave libre. El unico estado que alarma.
    """
    if not configured:
        return BackupHealthState.not_configured
    if mark_unreadable:
        return BackupHealthState.mark_unreadable
    if mark is None:
        return BackupHealthState.never_run if latest_good_at is None else BackupHealthState.ok
    if mark > now + FUTURE_CLOCK_SLACK:
        return BackupHealthState.mark_in_future
    if latest_good_at is not None and latest_good_at >= mark - MANIFEST_NAME_TOLERANCE:
        return BackupHealthState.ok
    if lock_held:
        return BackupHealthState.in_progress
    return BackupHealthState.failed


def _latest_good_instant(backups_directory: Path, now: datetime) -> datetime | None:
    newest = latest_good_backup(backups_directory, now=now)
    if newest is None:
        return None
    return datetime.strptime(newest.name, TIMESTAMP_FORMAT).replace(tzinfo=UTC)


def read_backup_health(
    mark_directory: Path,
    backups_directory: Path,
    *,
    configured: bool,
    lock_held: bool,
    now: datetime | None = None,
) -> BackupHealthState:
    """Lee la marca y la copia buena mas reciente del disco y decide el estado. `configured` y `lock_held` los
    inyecta el llamador: resolver el directorio o consultar `pg_locks` aqui acoplaria el modulo a la configuracion y
    a la base. Sin contrasena no se toca el disco.

    Los dos directorios son DISTINTOS a proposito y ninguno tiene valor por omision; no los unifiques:

    - `mark_directory` es el volumen de instancia (`/data/instance`), donde vive `backup-attempt`. Vive ahi porque una
      restauracion no se lleva ese volumen y porque, si lo que falla es el destino de las copias, la marca no podria
      escribirse alli (`m25-p7-plan.md` §2.2).
    - `backups_directory` es `<backup_root>/<instance_id>`, donde viven las copias. `latest_good_backup` compara el
      `instance_id` del manifiesto con el NOMBRE de este directorio, asi que solo puede recibir el directorio de
      copias. Con el de instancia no encontraria nunca ninguna copia buena y el estado saldria `never_run` o
      `failed` siempre, incluso con copias perfectas."""
    moment = now or datetime.now(UTC)
    if not configured:
        return BackupHealthState.not_configured
    try:
        mark = read_attempt_mark(mark_directory)
        mark_unreadable = False
    except UnreadableAttemptMarkError:
        mark = None
        mark_unreadable = True
    return decide_backup_health(
        configured=configured,
        mark=mark,
        mark_unreadable=mark_unreadable,
        lock_held=lock_held,
        latest_good_at=_latest_good_instant(backups_directory, moment),
        now=moment,
    )
