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
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.backup_pass import BackupPassOutcome, BackupPassStatus
from melora.backup.failure_mark import (
    UnreadableAttemptMarkError,
    read_attempt_mark,
    read_backup_health,
)
from melora.backup.nightly import backup_instant
from melora.backup.retention import RETAINED_BACKUP_COUNT, UncountedBackup, scan_backups
from melora.data.advisory_lock import backup_pass_lock_is_held
from melora.identity.permissions import Permission
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.lastfm.purge_pending_marker import PURGE_PENDING_MARKER_NAME
from melora.platform.config import Settings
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


class StartResult(StrEnum):
    STARTED = "started"
    BUSY = "backup.busy"
    RESTORE_PENDING = "backup.restore_pending"
    NOT_CONFIGURED = "backup.not_configured"


_REFUSAL_DETAIL = {
    StartResult.BUSY: "Ya hay una copia de seguridad en curso.",
    StartResult.RESTORE_PENDING: "Hay una restauracion en curso: no se hace ninguna copia hasta que termine.",
    StartResult.NOT_CONFIGURED: "No hay contrasena de copia configurada.",
}

#: Cuanto espera la ruta a que la pasada pase sus compuertas (clave 15 y `restore-pending`) antes de responder 202.
#: Las dos son rapidas (un `pg_try_advisory_lock` y un `stat`); el volcado, que dura minutos, ya no se espera.
GATE_WINDOW_SECONDS = 3.0


class ManualBackupRunner:
    """Ejecuta «Back up now» en una tarea de fondo, una sola a la vez (M25 P7, `m25-p7-plan.md` §4 quinquies.2).

    - Una sola tarea: una segunda pulsacion con la primera viva responde `BUSY` SIN crear tarea (la clave 15 la
      habria rechazado igual, pero habriamos abierto una conexion y un hilo para nada).
    - La pasada comprueba ella misma `restore-pending` y toma la clave 15: aqui no se repiten (seria una carrera).
      Como solo ella sabe si las compuertas se abrieron, `start` espera `GATE_WINDOW_SECONDS`; si en ese tiempo la
      pasada ya termino saltada, se traduce a la negativa; si sigue viva (el volcado), es un 202.
    - `stop` cancela la tarea al apagar el servidor (lo llama el `lifespan`). La cancelacion suelta la clave 15; un
      `.partial` que quede lo barre la pasada siguiente.
    - El resultado NO se guarda aqui: vive en disco (marca del intento + copias) y lo lee la ruta de estado.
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

    async def start(self) -> StartResult:
        if not self._configured:
            return StartResult.NOT_CONFIGURED
        if self._task is not None and not self._task.done():
            return StartResult.BUSY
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
        return StartResult.STARTED

    async def _run(self) -> BackupPassOutcome:
        try:
            outcome = await self._run_pass()
        except Exception as error:  # noqa: BLE001 - solo la clase al log: el mensaje puede llevar rutas
            logger.error("admin.backup: la pasada manual lanzo (%s)", type(error).__name__)
            return BackupPassOutcome(BackupPassStatus.FAILED, error=error)
        logger.info("admin.backup: pasada manual terminada (%s)", outcome.status.value)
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


def build_admin_backup_router(
    read_status: Callable[[], Awaitable[dict[str, Any]]], runner: ManualBackupRunner | None = None
) -> APIRouter:
    """`runner` es opcional para que la ruta de estado se pueda montar sola.

    `POST /api/v1/admin/backups` responde 202 (la pasada dura minutos: el cliente sondea la ruta de estado) o 409
    con `code` `backup.busy`, `backup.restore_pending` o `backup.not_configured`: el servidor se niega y no ha
    cambiado nada. OJO: `backup.not_configured` NO se arregla esperando, asi que la pantalla no debe ofrecer
    «reintentar» para ese.
    """
    router = APIRouter()

    if runner is not None:

        @router.post(
            "/api/v1/admin/backups",
            include_in_schema=False,
            status_code=202,
            **requires_permission(Permission.SERVER_MAINTENANCE_RUN),
        )
        async def start_backup(request: Request) -> JSONResponse:
            result = await runner.start()
            if result is StartResult.STARTED:
                return JSONResponse(status_code=202, content={"status": "started"})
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
        return JSONResponse(status_code=200, content=body)

    return router
