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
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from melora.identity.permissions import Permission
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response

logger = logging.getLogger(__name__)

#: Segundos que sugiere `retry_after_s` si el volumen no se puede medir.
_STORAGE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


def build_admin_status_router(
    media_root: Path,
    *,
    disk_usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> APIRouter:
    """`media_root` es el volumen de medios que usa el proceso API (no se fija aquí)."""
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

    return router
