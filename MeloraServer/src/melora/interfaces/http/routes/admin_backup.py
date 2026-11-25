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
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.backup_pass import BackupPassOutcome, BackupPassStatus
from melora.backup.failure_mark import (
    UnreadableAttemptMarkError,
    read_attempt_mark,
    read_backup_health,
)
from melora.backup.nightly import NightlyResultMemory, backup_instant, result_body
from melora.backup.retention import RETAINED_BACKUP_COUNT, UncountedBackup, scan_backups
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


def _not_counted_body(item: UncountedBackup) -> dict[str, str]:
    return {"name": display_name(item.name), "reason": item.reason}


def build_backup_status_reader(
    engine: AsyncEngine, settings: Settings, mark_directory: Path
) -> Callable[[], Awaitable[dict[str, Any]]]:
    """Lector del estado. El `instance_id` se resuelve en CADA llamada: una restauracion lo cambia."""

    async def read_status() -> dict[str, Any]:
        mirror = await read_mirror_state(engine)
        lock_held = await backup_pass_lock_is_held(engine)
        return await asyncio.to_thread(
            _read_disk,
            mark_directory,
            Path(settings.backup_dir) / mirror.instance_id,
            configured=settings.db_backup.password is not None,
            lock_held=lock_held,
        )

    return read_status


#: Intervalo minimo entre el instante de la ultima copia BUENA y una pulsacion manual aceptada (D-397). Con la
#: retencion de 7, un intervalo de 1 h obliga a un atacante con una sesion robada a tardar mas de 6 h en expulsar los
#: puntos de recuperacion anteriores (con la nocturna de por medio), y a un operador legitimo le cubre «copia antes
#: de tocar algo» y «copia despues» sin esperar. Cuenta solo la copia BUENA: tras una pasada fallida se puede reintentar.
MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS = timedelta(hours=1)

TOO_RECENT_CODE = "backup.too_recent"
#: No se pudo leer cuando fue la ultima copia buena. «No saber» no abre la puerta: si no, la proteccion desapareceria
#: justo cuando el disco va mal.
INTERVAL_UNVERIFIABLE_CODE = "backup.interval_unverifiable"

#: Lee el instante de la ultima copia buena (`None` si no hay ninguna). Puede lanzar: lo decide la ruta.
LastGoodBackupReader = Callable[[], Awaitable[datetime | None]]
#: Escribe el apunte de auditoria de una pulsacion aceptada; recibe `(actor_user_id, actor_session_id)`. Estricto: si
#: lanza `DatabaseUnavailableError`, la pasada NO arranca (sin rastro no hay copia).
BackupRequestAuditor = Callable[[UUID, UUID], Awaitable[None]]


def _newest_good_backup_instant(backups_directory: Path, now: datetime) -> datetime | None:
    good, _ = scan_backups(backups_directory, now)
    return backup_instant(good[0]) if good else None


def build_last_good_backup_reader(engine: AsyncEngine, settings: Settings) -> LastGoodBackupReader:
    """Lector de la ultima copia buena. El `instance_id` se resuelve en CADA llamada: una restauracion lo cambia.

    Es de solo lectura (`scan_backups`). Un directorio ilegible, una raiz ausente o una base caida LANZAN: no se
    traducen a «no hay copias».
    """

    async def read_last_good_backup_at() -> datetime | None:
        mirror = await read_mirror_state(engine)
        return await asyncio.to_thread(
            _newest_good_backup_instant,
            Path(settings.backup_dir) / mirror.instance_id,
            datetime.now(UTC),
        )

    return read_last_good_backup_at


def remaining_wait(last_good_backup_at: datetime | None, now: datetime) -> timedelta | None:
    """Cuanto falta para poder pulsar, o `None` si se puede ya.

    El instante sale de un NOMBRE de directorio del disco, que puede mentir: una copia con fecha futura (reloj
    adelantado, directorio sembrado) no puede bloquear el boton mas de un intervalo.
    """
    if last_good_backup_at is None:
        return None
    remaining = last_good_backup_at + MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS - now
    if remaining <= timedelta(0):
        return None
    return min(remaining, MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS)


class StartResult(StrEnum):
    STARTED = "started"
    BUSY = "backup.busy"
    RESTORE_PENDING = "backup.restore_pending"
    NOT_CONFIGURED = "backup.not_configured"
    #: No se pudo comprobar `restore-pending` (volumen ilegible): no es un conflicto con nada que el operador pueda
    #: esperar, es un problema del servidor, y por eso va con 503 y no con 409.
    RESTORE_UNVERIFIABLE = "backup.restore_unverifiable"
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
    audit_request: BackupRequestAuditor | None = None,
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

    - `409 backup.too_recent`: la ultima copia BUENA es mas reciente que `MIN_INTERVAL_BETWEEN_MANUAL_BACKUPS`. El
      cuerpo lleva `retry_after_s` (segundos, redondeado hacia arriba), `next_allowed_at` (ISO, UTC) y la cabecera
      `Retry-After`: la pantalla puede ofrecer pulsar DE NUEVO a partir de ese instante, no antes. Es 409 y no 429
      para no confundirse con el limitador global de peticiones.
    - `503 backup.interval_unverifiable`: no se pudo leer la ultima copia buena (directorio ilegible, raiz ausente,
      base caida al resolver la instancia). NO se arranca: no saber no abre la puerta. No se arregla esperando.
    - `503 unavailable`: el apunte de auditoria no se pudo escribir; la pasada no ha arrancado.

    Con `runner`, `read_last_good_backup_at` es OBLIGATORIO (falta => `ValueError`): el intervalo no se desactiva en
    silencio. `audit_request=None` es el estado «apunte NO conectado» y se avisa en el log al montar.

    Si la pasada se intento y FALLO dentro de `GATE_WINDOW_SECONDS`, responde 500 con `code` `backup.failed`. No es
    409 porque las negativas significan «no he hecho nada» y aqui se intento; es 500 porque es un fallo del
    servidor, y el `code` lo distingue de un 500 generico y de `backup.busy`: la pantalla no ofrece el mismo boton.

    Con `runner`, la ruta de estado anade `last_manual_result_in_memory` (`null` si no ha habido pasada manual desde
    que arranco `api`). SOLO EN MEMORIA: se pierde al reiniciar `api` y no cubre las pasadas nocturnas.
    Con `nightly_memory`, anade `last_nightly_result_in_memory` con la misma forma y la misma salvedad.
    """
    router = APIRouter()

    if runner is not None:
        if read_last_good_backup_at is None:
            raise ValueError("Con `runner` hace falta `read_last_good_backup_at`: el intervalo minimo no es opcional")
        if audit_request is None:
            logger.warning("admin.backup: el apunte de auditoria de la copia manual NO esta conectado")

        async def interval_refusal(request_id: str | None) -> JSONResponse | None:
            try:
                last_good_backup_at = await read_last_good_backup_at()
            except Exception as error:  # noqa: BLE001 - solo la clase al log: el mensaje puede llevar rutas
                logger.error(
                    "admin.backup: no se pudo comprobar la ultima copia buena (%s) (request_id=%s)",
                    type(error).__name__,
                    request_id,
                )
                return problem_response(
                    status_code=503,
                    title="Servicio no disponible",
                    code=INTERVAL_UNVERIFIABLE_CODE,
                    detail=(
                        "No se pudo comprobar cuando fue la ultima copia de seguridad. No se hace ninguna copia "
                        "manual mientras no se pueda comprobar (revisa que el volumen de copias este montado y legible)."
                    ),
                    request_id=request_id,
                )
            now = datetime.now(UTC)
            wait = remaining_wait(last_good_backup_at, now)
            if wait is None:
                return None
            seconds = math.ceil(wait.total_seconds())
            response = problem_response(
                status_code=409,
                title="Conflicto",
                code=TOO_RECENT_CODE,
                detail="La ultima copia de seguridad es demasiado reciente: espera antes de hacer otra manual.",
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
            if audit_request is not None:
                try:
                    await audit_request(session.user_id, session.session_id)
                except DatabaseUnavailableError as error:
                    cause = error.__cause__
                    logger.error(
                        "admin.backup: no se pudo auditar la pulsacion (request_id=%s, cause=%s)",
                        request_id,
                        type(cause).__name__,
                    )
                    return problem_response(
                        status_code=503,
                        title="Servicio no disponible",
                        code="unavailable",
                        detail="No se pudo completar la operacion: la base de datos no esta disponible.",
                        request_id=request_id,
                    )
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
