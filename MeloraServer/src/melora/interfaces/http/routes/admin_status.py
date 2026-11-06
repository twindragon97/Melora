"""`GET /api/v1/admin/status/storage` (M16 S3, `m16-progress.md` §2).

Espacio libre y total del volumen de medios del proceso API, para la tarjeta
«Server free space» del escritorio. Exige `server.status.read` (Admin y Owner).

El valor es agregado de la instancia y revela el consumo global, por eso es de
administración y no viaja en `summary` ni en `/me/*`. No hay caché: `statvfs` es
barato. Si no se puede medir (la ruta no existe o falla el `stat`) responde
`503 storage_unavailable`; nunca un número inventado.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from melora.identity.permissions import Permission
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.platform.security_journal.health import JournalHealth

logger = logging.getLogger(__name__)

#: Segundos que sugiere `retry_after_s` si el volumen no se puede medir.
_STORAGE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


def build_admin_status_router(
    media_root: Path,
    *,
    disk_usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    read_journal_health: Callable[[], Awaitable[JournalHealth]] | None = None,
) -> APIRouter:
    """`media_root` es el volumen de medios que usa el proceso API (no se fija aquí).

    `read_journal_health` (M24a-1a S6) añade la alarma del diario de seguridad. Va aquí y no en `/healthz`:
    `/healthz` es público y lo sondea el HEALTHCHECK de Docker cada 10 s, así que no debe revelar el estado
    interno del diario ni volverse 503 por él (reiniciar `api` no arregla un volumen sin escritura).
    """
    router = APIRouter()

    @router.get(
        "/api/v1/admin/status/storage",
        include_in_schema=False,
        **requires_permission(Permission.SERVER_STATUS_READ),
    )
    async def read_storage(request: Request) -> JSONResponse:
        try:
            # `statvfs` es barato pero bloqueante: fuera del bucle de eventos.
            usage = await asyncio.to_thread(disk_usage, media_root)
        except OSError:
            # Mensaje fijo: la ruta es de la instancia y no hace falta en el log.
            request_id = getattr(request.state, "request_id", None)
            logger.error(
                "admin.status.storage: no se pudo medir el volumen de medios (request_id=%s)",
                request_id,
            )
            return problem_response(
                status_code=503,
                title="Servicio no disponible",
                code="storage_unavailable",
                detail="No se pudo medir el espacio del volumen de medios.",
                request_id=request_id,
                retry_after_s=_STORAGE_UNAVAILABLE_RETRY_AFTER_SECONDS,
            )
        total_bytes, _used_bytes, free_bytes = usage
        measured_at = now().astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        return JSONResponse(
            status_code=200,
            content={
                "free_bytes": int(free_bytes),
                "total_bytes": int(total_bytes),
                "measured_at": measured_at,
            },
        )

    if read_journal_health is not None:
        _add_security_journal_route(router, read_journal_health)

    return router


def _add_security_journal_route(
    router: APIRouter, read_journal_health: Callable[[], Awaitable[JournalHealth]]
) -> None:
    @router.get(
        "/api/v1/admin/status/security-journal",
        include_in_schema=False,
        **requires_permission(Permission.SERVER_STATUS_READ),
    )
    async def read_security_journal(request: Request) -> JSONResponse:
        try:
            health = await read_journal_health()
        except Exception as error:  # noqa: BLE001 - solo la clase al log: el mensaje puede llevar rutas
            request_id = getattr(request.state, "request_id", None)
            logger.error(
                "admin.status.security_journal: no se pudo leer (%s) (request_id=%s)",
                type(error).__name__,
                request_id,
            )
            return problem_response(
                status_code=503,
                title="Servicio no disponible",
                code="security_journal_status_unavailable",
                detail="No se pudo leer el estado del diario de seguridad.",
                request_id=request_id,
                retry_after_s=_STORAGE_UNAVAILABLE_RETRY_AFTER_SECONDS,
            )
        return JSONResponse(
            status_code=200,
            content={
                "alarm": health.is_alarm_active,
                "pending_lines": health.pending_lines,
                "oldest_pending_age_seconds": health.oldest_pending_age_seconds,
                "is_writable": health.is_writable,
            },
        )
