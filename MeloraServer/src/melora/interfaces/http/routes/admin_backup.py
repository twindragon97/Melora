"""`GET /api/v1/admin/status/backup` (M25 P7, `m25-p7-plan.md` §4 quinquies.1).

Estado de las copias de seguridad para la pantalla de administracion. Hermana de
`/api/v1/admin/status/security-journal`: exige `server.status.read` y, si no se puede leer, responde
`503 backup_status_unavailable` y nunca un estado inventado.

Es de SOLO LECTURA: no purga (usa `scan_backups`, no `purge_old_backups`) ni toma la clave 15 (usa
`backup_pass_lock_is_held`, que lee `pg_locks`). Ninguna ruta del host viaja en el cuerpo, solo nombres de directorio.

Dos directorios distintos, que no se pueden confundir: la marca del intento y el aviso de purgado viven en el volumen
de instancia (`mark_directory`); las copias en `<backup_dir>/<instance_id>`. Con el mismo para los dos, el estado
saldria `failed` siempre (ver `read_backup_health`).

Cuando algo no se puede determinar el cuerpo lo dice (`null`), no da el valor comodo:

- `lastfm_purge_pending`: `true` / `false` / `null`. `null` es «no se pudo comprobar» (EACCES en el directorio, por
  ejemplo): la pantalla no puede afirmar «no hay aviso» cuando no se sabe.
- `attempt_started_at` es `null` si no hay marca o si es ilegible; en el segundo caso `state` es `mark_unreadable`.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, tzinfo
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.backup_pass import BackupPassOutcome, BackupPassStatus
from melora.backup.database_dump import is_safe_instance_id
from melora.backup.failure_mark import (
    AttemptMarkIOError,
    AttemptMarkNameOccupiedError,
    GarbageAttemptMarkError,
    UnreadableAttemptMarkError,
    read_attempt_mark,
    read_backup_health,
)
from melora.backup.nightly import NIGHTLY_HOUR, NightlyResultMemory, backup_instant, result_body
from melora.backup.restore_notice_marker import (
    RestoreNoticeState,
    read_restore_notice,
    withdraw_restore_notice,
)
from melora.backup.retention import (
    FUTURE_CLOCK_SLACK,
    MANIFEST_NAME_TOLERANCE,
    RETAINED_BACKUP_COUNT,
    UncountedBackup,
    scan_backups,
)
from melora.data.advisory_lock import backup_pass_lock_is_held
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.lastfm.purge_pending_marker import PURGE_PENDING_MARKER_NAME
from melora.platform.config import Settings
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.safe_read import path_presence
from melora.platform.security_journal.startup import read_mirror_state
from melora.platform.storage_access import backup_volume_warning

logger = logging.getLogger(__name__)

_BACKUP_STATUS_RETRY_AFTER_SECONDS = 5

#: Tope de directorios que no cuentan que viajan en el cuerpo; `not_counted_total` lleva la cuenta completa.
MAX_NOT_COUNTED_LISTED = 50
#: Tope de caracteres del nombre mostrado: un nombre de disco puede ser arbitrariamente largo.
MAX_DISPLAY_NAME_LENGTH = 80


def display_name(name: str) -> str:
    """Nombre de directorio seguro para una respuesta HTTP y una pantalla.

    El nombre sale del disco y puede llevar saltos de linea, caracteres de control o texto bidireccional. `ascii()`
    escapa todo lo que no es ASCII imprimible (`\\n`, `\\x00`, `\\u202e`...) y se le quitan las comillas que anade; se
    acota a `MAX_DISPLAY_NAME_LENGTH`. Es un nombre PARA MOSTRAR, no para volver a usarlo como ruta.
    """
    escaped = ascii(name)[1:-1]
    if len(escaped) > MAX_DISPLAY_NAME_LENGTH:
        return escaped[:MAX_DISPLAY_NAME_LENGTH] + "..."
    return escaped


def _isoformat(instant: datetime | None) -> str | None:
    return None if instant is None else instant.astimezone(UTC).isoformat()


def _read_attempt_started_at(mark_directory: Path) -> datetime | None:
    try:
        return read_attempt_mark(mark_directory)
    except UnreadableAttemptMarkError:
        # El `state` ya dice `mark_unreadable`: aqui no hay instante que dar.
        return None


def _read_disk(
    mark_directory: Path, backups_directory: Path, *, configured: bool, lock_held: bool
) -> dict[str, Any]:
    now = datetime.now(UTC)
    state = read_backup_health(mark_directory, backups_directory, configured=configured, lock_held=lock_held, now=now)
    good, uncounted = scan_backups(backups_directory, now)
    last_backup_at = backup_instant(good[0]) if good else None
    return {
        "state": state.value,
        "last_backup_at": _isoformat(last_backup_at),
        "attempt_started_at": _isoformat(_read_attempt_started_at(mark_directory)),
        "retained_count": len(good),
        "retention_limit": RETAINED_BACKUP_COUNT,
        "not_counted": [_not_counted_body(item) for item in uncounted[:MAX_NOT_COUNTED_LISTED]],
        "not_counted_total": len(uncounted),
        "lastfm_purge_pending": path_presence(mark_directory / PURGE_PENDING_MARKER_NAME),
    }


def _restore_notice_body(instance_directory: Path) -> dict[str, Any]:
    """Cuerpo del aviso de frescura no probada. Siempre un objeto con `state`; las fechas solo en `raised`."""
    notice = read_restore_notice(instance_directory)
    if notice.state is RestoreNoticeState.RAISED:
        return {
            "state": notice.state.value,
            "raised_at": _isoformat(notice.raised_at),
            "backup_mark": _isoformat(notice.backup_mark),
        }
    return {"state": notice.state.value}


def _not_counted_body(item: UncountedBackup) -> dict[str, str]:
    return {"name": display_name(item.name), "reason": item.reason}


def build_backup_status_reader(
    engine: AsyncEngine, settings: Settings, mark_directory: Path
) -> Callable[[], Awaitable[dict[str, Any]]]:
    """Lector del estado. El `instance_id` se resuelve en CADA llamada: una restauracion lo cambia."""

    async def read_status() -> dict[str, Any]:
        mirror = await read_mirror_state(engine)
        lock_held = await backup_pass_lock_is_held(engine)
        # La ruta captura toda excepcion y responde 503: lanzar es la reaccion de esta capa, igual que el lector hermano.
        if not is_safe_instance_id(mirror.instance_id):
            raise ValueError("el instance_id del espejo no es un nombre de directorio seguro")
        body = await asyncio.to_thread(
            _read_disk,
            mark_directory,
            Path(settings.backup_dir) / mirror.instance_id,
            configured=settings.db_backup.password is not None,
            lock_held=lock_held,
        )
        body["restore_notice"] = await asyncio.to_thread(_restore_notice_body, mark_directory)
        # Derivados de configuracion, no de disco: por eso no pasan por el hilo de `_read_disk`.
        body["nightly_enabled"] = settings.nightly_backup_enabled
        body["nightly_run_hour"] = NIGHTLY_HOUR
        body["nightly_timezone"] = _timezone_name(settings.backup_timezone)
        # Resultado de la comprobacion de escritura hecha al arrancar `api`: repetirla en cada peticion crearia y
        # borraria un fichero en el volumen de copias en cada sondeo de la pantalla.
        body["volume_warning"] = backup_volume_warning()
        return body

    return read_status


def _timezone_name(zone: tzinfo) -> str:
    """Nombre de la zona de la nocturna: la clave IANA (`Europe/Madrid`) o `UTC`.

    `ZoneInfo` lleva `key`; la zona fija `UTC` de la libreria estandar no, y su `tzname` es `UTC`.

    NO admite `None` a proposito: `Settings.backup_timezone` esta declarado `tzinfo` con `UTC` por omision
    (`platform/config.py:437`) y `parse_backup_timezone` devuelve `UTC`, nunca `None`, asi que una rama para `None`
    seria codigo inalcanzable y una prueba que la fijara no probaria nada del sistema.

    El `or "UTC"` del final es la excepcion a eso, y no se contradice con el parrafo de arriba: `tzinfo.tzname` esta
    declarado `str | None`, asi que la reserva la exige el TIPO, no una sospecha. Desde `parse_backup_timezone` no se
    alcanza (`UTC.tzname` siempre dice `"UTC"` y un `ZoneInfo` sale por `key`), y por eso no lleva prueba propia.
    """
    key = getattr(zone, "key", None)
    return key if isinstance(key, str) else (zone.tzname(None) or "UTC")


#: Intervalo minimo entre el ultimo INTENTO de copia y una pulsacion manual aceptada (D-397, decision del owner
#: 2026-11-25). Con la retencion de 7, un intervalo de 1 h obliga a un atacante con una sesion robada a tardar mas de
#: 6 h en expulsar los puntos de recuperacion anteriores (con la nocturna de por medio), y a un operador legitimo le
#: cubre «copia antes de tocar algo» y «copia despues» sin esperar.
#:
#: Se mide desde el ultimo intento, haya salido bien o mal, y es una sola regla sin excepciones. CONSECUENCIA ACEPTADA:
#: tras un fallo NO se puede reintentar de inmediato. El motivo es que con un fallo persistente (disco lleno, destino
#: externo desconectado) nunca hay copia buena nueva, y si el intervalo solo contara las buenas cada pulsacion se
#: aceptaria y dejaria un volcado a medias abandonado. Asi la acumulacion queda limitada a una copia a medias por
#: hora, y la siguiente copia que funcione las barre todas.
MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS = timedelta(hours=1)

TOO_RECENT_CODE = "backup.too_recent"
#: No se pudo leer cuando fue el ultimo intento. «No saber» no abre la puerta: si no, la proteccion desapareceria
#: justo cuando el disco va mal. No se arregla esperando (permisos, volumen). Una marca con CONTENIDO basura no llega
#: aqui: se descarta como referencia y la pulsacion, cuya pasada la sobrescribe, es la cura. Un DIRECTORIO con el
#: nombre de la marca SI llega (con su propio `detail`): `os.replace` no puede sustituirlo, asi que ni esperar ni
#: pulsar lo cura, y solo lo retira el operador del volumen de instancia.
INTERVAL_UNVERIFIABLE_CODE = "backup.interval_unverifiable"

#: Fin de la frase del `detail` de `interval_unverifiable`: la marca vive en el volumen de instancia, y las copias en
#: el de copias; la causa esta en uno u otro segun quien falle.
_INSTANCE_VOLUME = "el volumen de instancia este montado y sea legible (ahi vive la marca del ultimo intento)"
_BACKUPS_VOLUME = "el volumen de copias este montado y legible"


def _volume_unverifiable_detail(volume: str) -> str:
    return (
        "No se pudo comprobar cuando fue el ultimo intento de copia de seguridad. No se hace ninguna "
        f"copia manual mientras no se pueda comprobar (revisa que {volume})."
    )

#: Lee el instante de la ultima copia buena (`None` si no hay ninguna). Puede lanzar: lo decide la ruta.
LastGoodBackupReader = Callable[[], Awaitable[datetime | None]]
#: Lee el instante de la marca del ultimo intento (`None` si no hay marca: instalacion nueva). Puede lanzar.
LastAttemptReader = Callable[[], Awaitable[datetime | None]]
#: Escribe el apunte de auditoria de una pulsacion aceptada; recibe `(actor_user_id, actor_session_id)`. Estricto: si
#: lanza `DatabaseUnavailableError`, la pasada NO arranca (sin rastro no hay copia).
BackupRequestAuditor = Callable[[UUID, UUID], Awaitable[None]]
#: Escribe el apunte del descarte del aviso de frescura; recibe `(actor_user_id, actor_session_id, raised_at,
#: backup_mark)`. Estricto: si lanza `DatabaseUnavailableError`, el aviso NO se borra.
RestoreNoticeDismissalAuditor = Callable[[UUID, UUID, datetime, datetime | None], Awaitable[None]]

RESTORE_NOTICE_UNREMOVABLE_CODE = "backup.restore_notice_unremovable"
RESTORE_NOTICE_UNVERIFIABLE_CODE = "backup.restore_notice_unverifiable"


def _newest_good_backup_instant(backups_directory: Path, now: datetime) -> datetime | None:
    good, _ = scan_backups(backups_directory, now)
    return backup_instant(good[0]) if good else None


def build_last_good_backup_reader(engine: AsyncEngine, settings: Settings) -> LastGoodBackupReader:
    """Lector de la ultima copia buena. El `instance_id` se resuelve en CADA llamada: una restauracion lo cambia.

    Es de solo lectura (`scan_backups`). Un directorio ilegible, una raiz ausente o un identificador de instancia que
    no es un componente de ruta seguro LANZAN: no se traducen a «no hay copias». La base caida lanza
    `DatabaseUnavailableError` (transitorio), que la ruta distingue de lo anterior.
    """

    async def read_last_good_backup_at() -> datetime | None:
        try:
            mirror = await read_mirror_state(engine)
        except (OSError, SQLAlchemyError) as error:
            raise DatabaseUnavailableError("No se pudo leer la instancia: la base de datos no respondio.") from error
        # El mismo filtro que el camino de escritura: el identificador sale de la base y se compone en una ruta.
        if not is_safe_instance_id(mirror.instance_id):
            raise ValueError("el instance_id del espejo no es un nombre de directorio seguro")
        return await asyncio.to_thread(
            _newest_good_backup_instant,
            Path(settings.backup_dir) / mirror.instance_id,
            datetime.now(UTC),
        )

    return read_last_good_backup_at


def build_last_attempt_reader(mark_directory: Path) -> LastAttemptReader:
    """Lector de la marca del ultimo intento, la que escribe la pasada tras pasar sus compuertas.

    `None` si no hay marca (instalacion nueva: no puede quedar bloqueada). Una marca ilegible LANZA, y la ruta trata
    las tres causas distinto: `GarbageAttemptMarkError` (contenido basura) se descarta como referencia, porque solo
    una pasada la cura y con la nocturna apagada esa pasada es la pulsacion misma; `AttemptMarkNameOccupiedError`
    (un directorio ocupa el nombre) NO se descarta, porque `os.replace` no lo sustituye y cada pulsacion acabaria en
    503: se niega con su propio `detail` y solo lo cura el operador; `AttemptMarkIOError` (fallo de E/S) tampoco se
    descarta: no saber no abre la puerta, y lo cura el operador arreglando el volumen de instancia.
    NO se autocura sola: sin nocturna, solo la cura una pulsacion aceptada."""

    async def read_last_attempt_at() -> datetime | None:
        return await asyncio.to_thread(read_attempt_mark, mark_directory)

    return read_last_attempt_at


def remaining_wait(last_attempt_at: datetime | None, now: datetime) -> timedelta | None:
    """Cuanto falta para poder pulsar, o `None` si se puede ya. El plazo es el real: no se recorta.

    Un instante mas alla de `FUTURE_CLOCK_SLACK` no llega aqui con valor: la ruta lo descarta como basura, de modo que
    el bloqueo maximo es intervalo + holgura y ningun plazo devuelto se recorta."""
    if last_attempt_at is None:
        return None
    remaining = last_attempt_at + MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS - now
    if remaining <= timedelta(0):
        return None
    return remaining


def latest_attempt_evidence(*instants: datetime | None) -> datetime | None:
    """El mas reciente de los instantes conocidos. La copia buena se suma a la marca porque el nombre de su
    directorio es el instante de INICIO de una pasada: si la marca se perdio (restauracion, fallo al escribirla), la
    copia buena sigue acotando el intervalo."""
    known = [instant for instant in instants if instant is not None]
    return max(known) if known else None


class StartResult(StrEnum):
    STARTED = "started"
    BUSY = "backup.busy"
    RESTORE_PENDING = "backup.restore_pending"
    NOT_CONFIGURED = "backup.not_configured"
    #: No se pudo comprobar `restore-pending` (volumen ilegible): no es un conflicto con nada que el operador pueda
    #: esperar, es un problema del servidor, y por eso va con 503 y no con 409.
    RESTORE_UNVERIFIABLE = "backup.restore_unverifiable"
    #: No se pudo escribir la marca del intento en el volumen de instancia: sin ella el intervalo minimo no avanza,
    #: asi que la pasada se niega antes de volcar. Problema del servidor (503), no un conflicto.
    ATTEMPT_MARK_UNWRITABLE = "backup.attempt_mark_unwritable"
    #: Se intento y fallo dentro de la ventana: NO es una negativa (esas no han hecho nada).
    FAILED = "backup.failed"


_REFUSAL_DETAIL = {
    StartResult.BUSY: "Ya hay una copia de seguridad en curso.",
    StartResult.RESTORE_PENDING: "Hay una restauracion en curso: no se hace ninguna copia hasta que termine.",
    StartResult.NOT_CONFIGURED: "No hay contrasena de copia configurada.",
}
_RESTORE_UNVERIFIABLE_DETAIL = (
    "No se pudo comprobar el marcador de restauracion porque el volumen de instancia no se puede leer "
    "(revisa sus permisos y que este montado). No se hace ninguna copia mientras no se pueda comprobar."
)
_ATTEMPT_MARK_UNWRITABLE_DETAIL = (
    "No se pudo escribir la marca del intento en el volumen de instancia (revisa que este montado, que tenga "
    "espacio y que no sea de solo lectura). No se hace ninguna copia manual mientras no se pueda escribir."
)
_ATTEMPT_MARK_NAME_OCCUPIED_DETAIL = (
    "Un directorio ocupa el nombre de la marca del intento en el volumen de instancia, y ninguna copia puede "
    "sustituirlo. No se hace ninguna copia manual hasta que el operador retire ese directorio del volumen."
)
_FAILED_DETAIL ="La copia de seguridad se intento y fallo. El estado de las copias tiene el detalle."

#: Cuanto espera la ruta a que la pasada pase sus compuertas (clave 15 y `restore-pending`) antes de responder 202.
#: Discrimina por duracion: las compuertas tardan milisegundos (un `pg_try_advisory_lock` y un `stat`) y el volcado,
#: minutos. Si la base esta tan cargada que las compuertas no responden en este tiempo, la ruta responde 202 aunque la
#: pasada acabe saltada o fallida; eso degrada bien porque el resultado queda en `last_manual_result_in_memory` de la
#: ruta de estado, que es donde el cliente que recibio 202 debe mirar.
GATE_WINDOW_SECONDS = 3.0

#: Campo de la ruta de estado con el ultimo resultado de una pasada MANUAL. El sufijo avisa de su alcance: vive en la
#: memoria del proceso `api`, asi que se pierde al reiniciarlo y no cubre las pasadas nocturnas del worker. Un fallo
#: largo (el volcado) sobrevive porque deja la marca del intento en disco (`state`); el temprano, no.
LAST_RESULT_FIELD = "last_manual_result_in_memory"

#: `status` del campo anterior mientras la pasada corre: lleva solo `started_at`, el mismo que devolvio el 202. Al
#: terminar, el resultado conserva ese `started_at`, asi que el cliente distingue «esta pasada» de la anterior.
RUNNING_STATUS = "running"


#: Campo con el ultimo resultado de la copia NOCTURNA. Mismo criterio de sufijo: vive en la memoria de `api`
#: y se pierde al reiniciarlo. Un salto por cerrojo ocupado no pisa un resultado anterior (ver `NightlyResultMemory`).
LAST_NIGHTLY_RESULT_FIELD = "last_nightly_result_in_memory"


class ManualBackupRunner:
    """Ejecuta «Back up now» en una tarea de fondo, una sola a la vez (M25 P7, `m25-p7-plan.md` §4 quinquies.2).

    - Una sola tarea: una segunda pulsacion con la primera viva responde `BUSY` SIN crear tarea (la clave 15 la
      habria rechazado igual, pero habriamos abierto una conexion y un hilo para nada).
    - La pasada comprueba ella misma `restore-pending` y toma la clave 15: aqui no se repiten (seria una carrera).
      Como solo ella sabe si las compuertas se abrieron, `start` espera `GATE_WINDOW_SECONDS`; si en ese tiempo la
      pasada ya termino saltada, se traduce a la negativa; si sigue viva (el volcado), es un 202.
    - `stop` cancela la tarea al apagar el servidor (lo llama el `lifespan`). La cancelacion suelta la clave 15; un
      `.partial` que quede lo barre la pasada siguiente.
    - El resultado duradero vive en disco (marca del intento + copias) y lo lee la ruta de estado. Ademas se recuerda
      el ULTIMO resultado en memoria (`last_result`): es el unico sitio donde llegan `attempt_mark_error`,
      `retention_error` y un fallo anterior a la marca, que no dejan rastro en disco. Se pierde al reiniciar.
    """

    def __init__(
        self,
        run_pass: Callable[[], Awaitable[BackupPassOutcome]],
        *,
        configured: bool,
        gate_window_seconds: float = GATE_WINDOW_SECONDS,
    ) -> None:
        self._run_pass = run_pass
        self._configured = configured
        self._gate_window_seconds = gate_window_seconds
        self._task: asyncio.Task[BackupPassOutcome] | None = None
        self._last_result: dict[str, Any] | None = None
        self._started_at: str | None = None

    @property
    def last_result(self) -> dict[str, Any] | None:
        """Ultimo resultado de una pasada manual, SOLO EN MEMORIA: se pierde al reiniciar `api`."""
        return self._last_result

    @property
    def started_at(self) -> str | None:
        """Instante (ISO) en que arranco la ultima pasada manual; correlaciona el 202 con la ruta de estado."""
        return self._started_at

    def refusal_before_admission(self) -> StartResult | None:
        """Las negativas que se deciden en memoria, sin esperar nada. SINCRONA a proposito: entre esta comprobacion
        y `create_task` no puede haber un `await`, o dos pulsaciones crearian dos tareas."""
        if not self._configured:
            return StartResult.NOT_CONFIGURED
        if self._task is not None and not self._task.done():
            return StartResult.BUSY
        return None

    async def start(self) -> StartResult:
        refusal = self.refusal_before_admission()
        if refusal is not None:
            return refusal
        # El recuerdo anterior se sustituye ANTES de crear la tarea: si no, un sondeo tras pulsar leeria el resultado
        # de la pasada de hace una hora y el operador daria por buena una copia que aun no ha terminado.
        self._started_at = datetime.now(UTC).isoformat()
        self._last_result = {"status": RUNNING_STATUS, "started_at": self._started_at}
        task = asyncio.create_task(self._run(), name="manual-backup")
        self._task = task
        done, _ = await asyncio.wait({task}, timeout=self._gate_window_seconds)
        if task not in done:
            return StartResult.STARTED
        status = task.result().status
        if status is BackupPassStatus.SKIPPED_LOCK_BUSY:
            return StartResult.BUSY
        if status is BackupPassStatus.SKIPPED_RESTORE_PENDING:
            return StartResult.RESTORE_PENDING
        if status is BackupPassStatus.SKIPPED_RESTORE_UNVERIFIABLE:
            return StartResult.RESTORE_UNVERIFIABLE
        if status is BackupPassStatus.SKIPPED_ATTEMPT_MARK_UNWRITABLE:
            return StartResult.ATTEMPT_MARK_UNWRITABLE
        if status is BackupPassStatus.FAILED:
            return StartResult.FAILED
        return StartResult.STARTED

    async def _run(self) -> BackupPassOutcome:
        try:
            outcome = await self._run_pass()
        except Exception as error:  # noqa: BLE001 - solo la clase al log: el mensaje puede llevar rutas
            logger.error("admin.backup: la pasada manual lanzo (%s)", type(error).__name__)
            outcome = BackupPassOutcome(BackupPassStatus.FAILED, error=error)
        else:
            logger.info("admin.backup: pasada manual terminada (%s)", outcome.status.value)
        self._last_result = {**result_body(outcome, datetime.now(UTC)), "started_at": self._started_at}
        return outcome

    async def stop(self) -> None:
        task = self._task
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def _database_unavailable_response(request_id: str | None) -> JSONResponse:
    """503 transitorio: lleva plazo (cuerpo y cabecera), a diferencia de `backup.interval_unverifiable`."""
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar la operacion: la base de datos no esta disponible.",
        request_id=request_id,
        retry_after_s=_BACKUP_STATUS_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_BACKUP_STATUS_RETRY_AFTER_SECONDS)
    return response


def _refusal_response(
    result: StartResult, request_id: str | None
) -> JSONResponse:
    return problem_response(
        status_code=409,
        title="Conflicto",
        code=result.value,
        detail=_REFUSAL_DETAIL[result],
        request_id=request_id,
    )


def build_admin_backup_router(
    read_status: Callable[[], Awaitable[dict[str, Any]]],
    runner: ManualBackupRunner | None = None,
    nightly_memory: NightlyResultMemory | None = None,
    *,
    read_last_good_backup_at: LastGoodBackupReader | None = None,
    read_last_attempt_at: LastAttemptReader | None = None,
    audit_request: BackupRequestAuditor | None = None,
    restore_notice_directory: Path | None = None,
    audit_restore_notice_dismissal: RestoreNoticeDismissalAuditor | None = None,
) -> APIRouter:
    """`runner` es opcional para que la ruta de estado se pueda montar sola.

    `POST /api/v1/admin/backups` responde 202 (la pasada dura minutos: el cliente sondea la ruta de estado) o 409
    con `code` `backup.busy`, `backup.restore_pending` o `backup.not_configured`: el servidor se niega y no ha
    cambiado nada. OJO: `backup.not_configured` NO se arregla esperando, asi que la pantalla no debe ofrecer
    «reintentar» para ese.

    D-397, orden de las comprobaciones (cada una antes de la siguiente): `not_configured`/`busy` (en memoria) ->
    intervalo minimo -> apunte de auditoria -> `runner.start()`. Por eso el apunte solo existe para pulsaciones
    ACEPTADAS (quien la pidio); una negativa no se audita. Con dos pulsaciones simultaneas la segunda puede quedar
    auditada y luego recibir `backup.busy` del `start()`: el apunte dice «la pidio», que es cierto.

    - `409 backup.too_recent`: el ultimo INTENTO (bueno o fallido; ver `MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS`) es mas
      reciente que el intervalo. El cuerpo lleva `retry_after_s` (segundos, redondeado hacia arriba), `next_allowed_at`
      (ISO, UTC) y la cabecera `Retry-After`: la pantalla puede ofrecer pulsar DE NUEVO a partir de ese instante, no
      antes. Es 409 y no 429 para no confundirse con el limitador global de peticiones. Tras un fallo tampoco se
      puede reintentar de inmediato (decision del owner).
    - `503 backup.interval_unverifiable`: no se pudo leer cuando fue el ultimo intento (directorio de copias ilegible,
      raiz ausente, o fallo de E/S sobre la marca, que vive en el volumen de INSTANCIA). NO se arranca: no saber no
      abre la puerta. No se arregla esperando. Una marca con contenido basura o fecha futura NO da este 503: se
      descarta como referencia y la pulsacion aceptada es la cura.
    - `503 unavailable` (con `retry_after_s`): base de datos no disponible al resolver la instancia o al escribir el
      apunte de auditoria; transitorio, y la pasada no ha arrancado.

    Con `runner`, `read_last_good_backup_at`, `read_last_attempt_at` y `audit_request` son OBLIGATORIOS (falta =>
    `ValueError`): ni el intervalo ni el apunte se desactivan en silencio por un cableado olvidado.

    `503 backup.restore_unverifiable`: no se pudo comprobar `restore-pending`. `503 backup.attempt_mark_unwritable`:
    no se pudo escribir la marca del intento en el volumen de instancia; la pasada manual se niega ANTES de volcar
    (sin marca el intervalo minimo no avanzaria y cada pulsacion dejaria un `.partial`). La nocturna no se niega.

    Si la pasada se intento y FALLO dentro de `GATE_WINDOW_SECONDS`, responde 500 con `code` `backup.failed`. No es
    409 porque las negativas significan «no he hecho nada» y aqui se intento; es 500 porque es un fallo del
    servidor, y el `code` lo distingue de un 500 generico y de `backup.busy`: la pantalla no ofrece el mismo boton.

    Con `runner`, la ruta de estado anade `last_manual_result_in_memory` (`null` si no ha habido pasada manual desde
    que arranco `api`). SOLO EN MEMORIA: se pierde al reiniciar `api` y no cubre las pasadas nocturnas.
    Con `nightly_memory`, anade `last_nightly_result_in_memory` con la misma forma y la misma salvedad.

    `POST /api/v1/admin/backups/restore-notice/dismiss` (solo el Owner) descarta el aviso de frescura no probada, y
    se monta si llegan `restore_notice_directory` y `audit_restore_notice_dismissal` (una sin la otra => `ValueError`).
    Sin aviso responde 204 sin auditar. Con aviso: apunte de auditoria estricto, luego borrado, 204. Si la auditoria
    falla, 503 `unavailable` y el aviso sigue. Si el borrado falla tras auditar, 503 `backup.restore_notice_unremovable`.
    Si hay algo con ese nombre que no se puede leer, 503 `backup.restore_notice_unverifiable` sin auditar ni borrar: sin
    saber que se descarta no hay apunte fiel, y lo retira el operador del volumen de instancia.
    """
    router = APIRouter()

    if (restore_notice_directory is None) != (audit_restore_notice_dismissal is None):
        raise ValueError(
            "`restore_notice_directory` y `audit_restore_notice_dismissal` van juntos: sin apunte no se descarta"
        )
    if restore_notice_directory is not None and audit_restore_notice_dismissal is not None:
        notice_directory = restore_notice_directory
        audit_dismissal = audit_restore_notice_dismissal

        @router.post(
            "/api/v1/admin/backups/restore-notice/dismiss",
            include_in_schema=False,
            status_code=204,
            **requires_permission(Permission.SERVER_RESTORE_NOTICE_DISMISS),
        )
        async def dismiss_restore_notice(
            request: Request, session: AuthenticatedSession = Depends(require_session)
        ) -> Response:
            request_id = getattr(request.state, "request_id", None)
            notice = await asyncio.to_thread(read_restore_notice, notice_directory)
            if notice.state is RestoreNoticeState.NONE:
                return Response(status_code=204)
            if notice.state is RestoreNoticeState.UNVERIFIABLE or notice.raised_at is None:
                logger.error("admin.backup: el aviso de restauracion no se pudo leer (request_id=%s)", request_id)
                return problem_response(
                    status_code=503,
                    title="Servicio no disponible",
                    code=RESTORE_NOTICE_UNVERIFIABLE_CODE,
                    detail=(
                        "Hay un aviso de restauracion en el volumen de instancia que no se puede leer, asi que no "
                        "se descarta. Revisa sus permisos y su contenido: solo lo retira el operador."
                    ),
                    request_id=request_id,
                )
            try:
                await audit_dismissal(session.user_id, session.session_id, notice.raised_at, notice.backup_mark)
            except DatabaseUnavailableError as error:
                logger.error(
                    "admin.backup: no se pudo auditar el descarte del aviso (request_id=%s, cause=%s)",
                    request_id,
                    type(error.__cause__).__name__,
                )
                return _database_unavailable_response(request_id)
            try:
                await asyncio.to_thread(withdraw_restore_notice, notice_directory)
            except OSError as error:
                logger.error(
                    "admin.backup: no se pudo retirar el aviso de restauracion (%s) (request_id=%s)",
                    type(error).__name__,
                    request_id,
                )
                return problem_response(
                    status_code=503,
                    title="Servicio no disponible",
                    code=RESTORE_NOTICE_UNREMOVABLE_CODE,
                    detail=(
                        "El descarte quedo apuntado pero no se pudo retirar el aviso del volumen de instancia "
                        "(revisa sus permisos y que no sea de solo lectura). Puedes volver a intentarlo."
                    ),
                    request_id=request_id,
                )
            return Response(status_code=204)

    if runner is not None:
        if read_last_good_backup_at is None:
            raise ValueError("Con `runner` hace falta `read_last_good_backup_at`: el intervalo minimo no es opcional")
        if read_last_attempt_at is None:
            raise ValueError("Con `runner` hace falta `read_last_attempt_at`: el intervalo minimo no es opcional")
        if audit_request is None:
            raise ValueError("Con `runner` hace falta `audit_request`: sin apunte de auditoria no hay copia manual")

        def interval_unverifiable(request_id: str | None, *, detail: str) -> JSONResponse:
            # `detail` es obligatorio y no tiene valor por omision: no hay forma de llegar a un texto con «None».
            # El texto generico por volumen lo construye `_volume_unverifiable_detail`.
            return problem_response(
                status_code=503,
                title="Servicio no disponible",
                code=INTERVAL_UNVERIFIABLE_CODE,
                detail=detail,
                request_id=request_id,
            )

        async def read_attempt_mark(request_id: str | None) -> tuple[datetime | None, JSONResponse | None]:
            """(marca, None) o (None, respuesta 503). Una marca basura se descarta: (None, None)."""
            try:
                return await read_last_attempt_at(), None
            except GarbageAttemptMarkError:
                # Contenido basura: solo una pasada lo cura, y el camino manual se niega si no puede escribir la
                # marca, asi que descartarla no abre un bucle de pulsaciones.
                logger.warning("admin.backup: se descarta una marca de intento ilegible (request_id=%s)", request_id)
                return None, None
            except AttemptMarkNameOccupiedError:
                # No es basura curable: `os.replace` no sustituye un directorio, asi que aceptar la pulsacion daria un
                # 503 en cada intento. Se niega aqui, nombrando la causa real.
                logger.error("admin.backup: un directorio ocupa el nombre de la marca (request_id=%s)", request_id)
                return None, interval_unverifiable(request_id, detail=_ATTEMPT_MARK_NAME_OCCUPIED_DETAIL)
            except AttemptMarkIOError as error:
                logger.error(
                    "admin.backup: fallo de E/S al leer la marca del ultimo intento (cause=%s) (request_id=%s)",
                    type(error.__cause__).__name__,
                    request_id,
                )
                return None, interval_unverifiable(request_id, detail=_volume_unverifiable_detail(_INSTANCE_VOLUME))
            except DatabaseUnavailableError as error:
                logger.error(
                    "admin.backup: base no disponible al comprobar el intervalo (cause=%s) (request_id=%s)",
                    type(error.__cause__).__name__,
                    request_id,
                )
                return None, _database_unavailable_response(request_id)
            except Exception as error:  # noqa: BLE001 - solo la clase al log: el mensaje puede llevar rutas
                logger.error(
                    "admin.backup: no se pudo comprobar el ultimo intento (%s) (request_id=%s)",
                    type(error).__name__,
                    request_id,
                )
                return None, interval_unverifiable(request_id, detail=_volume_unverifiable_detail(_INSTANCE_VOLUME))

        async def read_good_backup(request_id: str | None) -> tuple[datetime | None, JSONResponse | None]:
            """(copia buena, None) o (None, respuesta 503 que solo se usa si la marca no basta)."""
            try:
                return await read_last_good_backup_at(), None
            except DatabaseUnavailableError as error:
                logger.error(
                    "admin.backup: base no disponible al comprobar el intervalo (cause=%s) (request_id=%s)",
                    type(error.__cause__).__name__,
                    request_id,
                )
                return None, _database_unavailable_response(request_id)
            except Exception as error:  # noqa: BLE001 - solo la clase al log: el mensaje puede llevar rutas
                logger.error(
                    "admin.backup: no se pudo comprobar la ultima copia buena (%s) (request_id=%s)",
                    type(error).__name__,
                    request_id,
                )
                return None, interval_unverifiable(request_id, detail=_volume_unverifiable_detail(_BACKUPS_VOLUME))

        async def interval_refusal(request_id: str | None) -> JSONResponse | None:
            # La marca es la referencia principal (D-397: el intervalo cuenta desde el ULTIMO INTENTO) y su fallo de
            # E/S niega siempre: un intento fallido no deja copia buena, asi que la copia buena no acota los
            # intentos. La copia buena es solo respaldo para cuando la marca se perdio: si ella falla y la marca es
            # legible, se usa la marca; si falla y no hay marca utilizable, ausente + ciego no se distingue de
            # «la marca se perdio en una restauracion», y niega.
            last_attempt_at, mark_failure = await read_attempt_mark(request_id)
            if mark_failure is not None:
                return mark_failure
            last_good_backup_at, good_failure = await read_good_backup(request_id)
            now = datetime.now(UTC)
            # Un instante mas alla de la holgura que el estado llama «futuro» es basura, no una incognita: se
            # descarta y la referencia sale de los que quedan. Sin ninguno no hay bloqueo, y la pulsacion aceptada
            # (cuya pasada reescribe la marca) es la cura. Bloqueo maximo: intervalo + holgura. Recortar el plazo
            # en vez de descartar lo bloquearia para siempre, porque se recalcula en cada peticion.
            limit = now + FUTURE_CLOCK_SLACK
            if (last_good_backup_at is not None and last_good_backup_at > limit) or (
                last_attempt_at is not None and last_attempt_at > limit
            ):
                logger.warning("admin.backup: se descarta un intento con fecha futura (request_id=%s)", request_id)
            usable_mark = last_attempt_at if last_attempt_at is not None and last_attempt_at <= limit else None
            if good_failure is not None and usable_mark is None:
                return good_failure
            usable_good = (
                last_good_backup_at if last_good_backup_at is not None and last_good_backup_at <= limit else None
            )
            reference = latest_attempt_evidence(usable_good, usable_mark)
            wait = remaining_wait(reference, now)
            if wait is None:
                return None
            seconds = math.ceil(wait.total_seconds())
            # Misma regla de «resuelta» que `decide_backup_health`: la marca lleva microsegundos y el nombre de la
            # copia esta truncado a segundos, asi que tras una copia buena la marca es MAYOR que ella. Con `==` ese
            # caso normal se llamaba «intento que pudo no dejar copia» mientras el estado decia `ok`.
            mark_is_resolved = (
                usable_mark is not None
                and usable_good is not None
                and usable_good - usable_mark >= -MANIFEST_NAME_TOLERANCE
            )
            if usable_mark is not None and not mark_is_resolved:
                detail = (
                    "El ultimo intento de copia de seguridad es demasiado reciente (puede no haber dejado ninguna "
                    "copia): espera antes de hacer otra manual."
                )
            else:
                detail = "La ultima copia de seguridad es demasiado reciente: espera antes de hacer otra manual."
            response = problem_response(
                status_code=409,
                title="Conflicto",
                code=TOO_RECENT_CODE,
                detail=detail,
                request_id=request_id,
                retry_after_s=seconds,
                extra={"next_allowed_at": _isoformat(now + wait)},
            )
            response.headers[RETRY_AFTER_HEADER] = str(seconds)
            return response

        @router.post(
            "/api/v1/admin/backups",
            include_in_schema=False,
            status_code=202,
            **requires_permission(Permission.SERVER_MAINTENANCE_RUN),
        )
        async def start_backup(
            request: Request, session: AuthenticatedSession = Depends(require_session)
        ) -> JSONResponse:
            request_id = getattr(request.state, "request_id", None)
            early_refusal = runner.refusal_before_admission()
            if early_refusal is not None:
                return _refusal_response(early_refusal, request_id)
            too_recent = await interval_refusal(request_id)
            if too_recent is not None:
                return too_recent
            try:
                await audit_request(session.user_id, session.session_id)
            except DatabaseUnavailableError as error:
                logger.error(
                    "admin.backup: no se pudo auditar la pulsacion (request_id=%s, cause=%s)",
                    request_id,
                    type(error.__cause__).__name__,
                )
                return _database_unavailable_response(request_id)
            result = await runner.start()
            if result is StartResult.STARTED:
                return JSONResponse(
                    status_code=202, content={"status": "started", "started_at": runner.started_at}
                )
            if result is StartResult.RESTORE_UNVERIFIABLE:
                return problem_response(
                    status_code=503,
                    title="Servicio no disponible",
                    code=result.value,
                    detail=_RESTORE_UNVERIFIABLE_DETAIL,
                    request_id=getattr(request.state, "request_id", None),
                )
            if result is StartResult.ATTEMPT_MARK_UNWRITABLE:
                return problem_response(
                    status_code=503,
                    title="Servicio no disponible",
                    code=result.value,
                    detail=_ATTEMPT_MARK_UNWRITABLE_DETAIL,
                    request_id=getattr(request.state, "request_id", None),
                )
            if result is StartResult.FAILED:
                return problem_response(
                    status_code=500,
                    title="La copia de seguridad fallo",
                    code=result.value,
                    detail=_FAILED_DETAIL,
                    request_id=getattr(request.state, "request_id", None),
                )
            return problem_response(
                status_code=409,
                title="Conflicto",
                code=result.value,
                detail=_REFUSAL_DETAIL[result],
                request_id=getattr(request.state, "request_id", None),
            )

    @router.get(
        "/api/v1/admin/status/backup",
        include_in_schema=False,
        **requires_permission(Permission.SERVER_STATUS_READ),
    )
    async def read_backup_status(request: Request) -> JSONResponse:
        try:
            body = await read_status()
        except Exception as error:  # noqa: BLE001 - solo la clase al log: el mensaje puede llevar rutas
            request_id = getattr(request.state, "request_id", None)
            logger.error(
                "admin.status.backup: no se pudo leer (%s) (request_id=%s)",
                type(error).__name__,
                request_id,
            )
            return problem_response(
                status_code=503,
                title="Servicio no disponible",
                code="backup_status_unavailable",
                detail="No se pudo leer el estado de las copias de seguridad.",
                request_id=request_id,
                retry_after_s=_BACKUP_STATUS_RETRY_AFTER_SECONDS,
            )
        if runner is not None:
            body = {**body, LAST_RESULT_FIELD: runner.last_result}
        if nightly_memory is not None:
            body = {**body, LAST_NIGHTLY_RESULT_FIELD: nightly_memory.last_result}
        return JSONResponse(status_code=200, content=body)

    return router
