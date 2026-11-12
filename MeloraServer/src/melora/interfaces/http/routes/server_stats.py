"""`GET /api/v1/server/stats` (M24b S1, `m24b-instance.md` §2.1): tarjeta del servidor.

Cualquier sesión válida, sin permiso específico (D-357.3). Solo agregados de instancia: versión de
producto, pistas con audio, álbumes con alguna de ellas y espacio del volumen de medios. Sin usuarios,
fechas de adquisición ni pistas. No se empuja en vivo.

La versión va aquí y no en el handshake público (`routes/server.py`): allí la vería cualquiera que
alcance el puerto. Se lee una vez, al construir el router.
"""

from __future__ import annotations

import importlib.metadata
import logging
import shutil
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.library_counts import read_library_counts
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.interfaces.http.volume_measurement import measure_volume
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

#: `[project] name` de `MeloraServer/pyproject.toml`.
PACKAGE_NAME = "melora-server"


def build_server_stats_router(
    engine: AsyncEngine,
    media_root: Path,
    *,
    disk_usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> APIRouter:
    router = APIRouter()
    # Una vez, al construir: los metadatos del paquete instalado no cambian con el proceso en marcha.
    server_version = importlib.metadata.version(PACKAGE_NAME)

    @router.get("/api/v1/server/stats", include_in_schema=False, **requires_session_only())
    async def read_server_stats(
        request: Request, _session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        try:
            async with engine.connect() as connection:
                counts = await read_library_counts(connection)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            request_id = request_id_of(request)
            logger.error("server.stats: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        try:
            disk: dict[str, object] | None = (
                await measure_volume(media_root, disk_usage, now)
            ).as_body()
        except OSError:
            # Una cifra que falla no tumba la tarjeta entera; mensaje fijo, la ruta es de la instancia.
            logger.error(
                "server.stats: no se pudo medir el volumen de medios (request_id=%s)",
                request_id_of(request),
            )
            disk = None
        return JSONResponse(
            status_code=200,
            content={
                "server_version": server_version,
                "track_count": counts.track_count,
                "album_count": counts.album_count,
                "disk": disk,
            },
        )

    return router
