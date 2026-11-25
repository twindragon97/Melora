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
import stat
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from melora.backup.database_dump import TIMESTAMP_FORMAT
from melora.backup.retention import FUTURE_CLOCK_SLACK, MANIFEST_NAME_TOLERANCE, latest_good_backup
from melora.platform.safe_read import NotARegularFileError, read_regular_file_capped

ATTEMPT_MARK_NAME = "backup-attempt"

_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)
_MARK_READ_LIMIT = 256  # el mismo tope que la marca de agua del purgado: una fecha ISO cabe de sobra


class UnreadableAttemptMarkError(Exception):
    """La marca existe pero no se puede leer o interpretar. Base de dos causas con CURA distinta; el llamador que no
    necesita distinguirlas (`read_backup_health`) captura esta.

    No se devuelve `None`: eso diria «nunca hubo intento» y un fallo ilegible acabaria como `ok` o `never_run` en
    silencio. El llamador lo traduce a `mark_unreadable`. El mensaje es un texto fijo, sin contenido de la marca.
    """


class GarbageAttemptMarkError(UnreadableAttemptMarkError):
    """El CONTENIDO de la marca es basura: un enlace o una FIFO con ese nombre, demasiado grande, sin zona horaria o
    sin ser una fecha. Lo cura una pasada, que la sobrescribe (`os.replace` sustituye un fichero, un enlace o una
    FIFO): quien la lee para decidir una pulsacion manual la descarta como referencia (igual que una fecha futura) y
    la pulsacion es la cura. NO cubre un directorio con ese nombre: `os.replace` no puede sustituirlo, y eso es
    `AttemptMarkNameOccupiedError`."""


class AttemptMarkNameOccupiedError(UnreadableAttemptMarkError):
    """Un DIRECTORIO ocupa el nombre de la marca. Ninguna pasada lo cura (`os.replace(temporal, directorio)` falla),
    asi que NO se descarta como referencia: solo lo cura el operador retirando el directorio del volumen de instancia."""


class AttemptMarkIOError(UnreadableAttemptMarkError):
    """Fallo de E/S al leer la marca (`OSError`). El contenido puede estar bien: lo cura el operador arreglando el
    volumen de instancia, no una pasada, asi que NO se descarta."""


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


def _read_mark_bytes(mark: Path) -> bytes | None:
    """Contenido de la marca, o `None` si no existe. Solo se lee un fichero corriente y con tope: un enlace, una FIFO
    o un fichero enorme plantados con ese nombre son ilegibles, no un cuelgue ni un `MemoryError`. La lectura
    endurecida esta en `melora.platform.safe_read`."""
    try:
        raw = read_regular_file_capped(mark, _MARK_READ_LIMIT)
    except NotARegularFileError:
        try:
            is_directory = stat.S_ISDIR(os.lstat(mark).st_mode)
        except OSError as error:
            raise AttemptMarkIOError("la marca de intento de copia no se pudo leer") from error
        if is_directory:
            raise AttemptMarkNameOccupiedError("un directorio ocupa el nombre de la marca de intento de copia") from None
        raise GarbageAttemptMarkError("la marca de intento de copia no es un fichero corriente") from None
    except OSError as error:
        raise AttemptMarkIOError("la marca de intento de copia no se pudo leer") from error
    if raw is None:
        return None
    if len(raw) > _MARK_READ_LIMIT:
        raise GarbageAttemptMarkError("la marca de intento de copia es demasiado grande")
    return raw


def read_attempt_mark(instance_directory: Path) -> datetime | None:
    """Instante UTC (con zona) del ultimo intento, o `None` si no hay marca. Si existe y no se puede leer o
    interpretar, o es naive, lanza `UnreadableAttemptMarkError`: nunca se degrada un ilegible a `None`.

    GEMELO de `read_last_purge_watermark` (`melora/lastfm/purge_pending_marker.py`): mismo directorio, mismo modelo de
    amenaza, mismo tope de 256 bytes, y desde D-396 el mismo lector (`melora.platform.safe_read`), asi que un
    endurecimiento ya no puede quedarse en una sola copia.

    La conversion a UTC va DENTRO del `try` (`0001-01-01T00:00:00+05:00` lanza `OverflowError`, que no es
    `ValueError`)."""
    raw = _read_mark_bytes(instance_directory / ATTEMPT_MARK_NAME)
    if raw is None:
        return None
    try:
        parsed = datetime.fromisoformat(raw.decode("utf-8").strip())
        if parsed.tzinfo is None:
            raise GarbageAttemptMarkError("la marca de intento de copia no lleva zona horaria")
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError) as error:  # UnicodeDecodeError es ValueError
        raise GarbageAttemptMarkError("la marca de intento de copia no es una fecha valida") from error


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

    A prueba de fechas extremas: toda la aritmetica es resta entre fechas (ver abajo), asi que una marca del ano 1 o
    del 9999, llegue de donde llegue (el lector la filtra, pero esta funcion es inyectable), da un estado y no un
    `OverflowError`. No anade ninguna constante de reloj.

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
    # Solo restas entre fechas: `datetime - datetime` da un `timedelta` y no desborda nunca, mientras que
    # `datetime +/- timedelta` lanza `OverflowError` en los extremos (`0001-01-01 - tolerancia`, `9999-12-31 +
    # holgura`). Es equivalente a `mark > now + holgura` y a `latest_good_at >= mark - tolerancia`, al microsegundo.
    if mark - now > FUTURE_CLOCK_SLACK:
        return BackupHealthState.mark_in_future
    if latest_good_at is not None and latest_good_at - mark >= -MANIFEST_NAME_TOLERANCE:
        return BackupHealthState.ok
    if lock_held:
        return BackupHealthState.in_progress
    return BackupHealthState.failed


def _latest_good_instant(backups_directory: Path, now: datetime) -> datetime | None:
    # `latest_good_backup` ya devuelve `None` si falta SOLO el directorio de la instancia (primera copia). Si falta
    # la raiz (volumen sin montar) lanza `BackupRootMissingError`, y un directorio ilegible lanza `PermissionError`:
    # no se absorben aqui, porque la pantalla diria «nunca se ha hecho una copia» cuando la verdad es «no puedo mirar».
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

    Si `backups_directory` no existe pero su padre (la raiz de copias) si, se lee como «no hay ninguna copia»: es la
    primera vez (el estado sale `never_run`, o `failed`/`in_progress` si ya hay marca). Si falta la RAIZ lanza
    `BackupRootMissingError` (volumen sin montar): no es una instalacion nueva. Un directorio ilegible (`EACCES`)
    tambien sigue lanzando. Un punto de montaje vacio presente no se distingue de una raiz nueva (limite conocido).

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
