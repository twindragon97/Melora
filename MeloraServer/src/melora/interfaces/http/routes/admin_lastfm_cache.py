"""`GET /api/v1/admin/status/lastfm-cache` (M24b S2b, `m24b-instance.md` §2.2).

Bloque de caché de Last.fm para la pantalla Storage. Exige `server.status.read`. Solo agregados de
instancia: `loved` y `profile` salen de fuentes privadas de usuario, así que nunca se publican por
separado, solo sumadas en `private_bytes` (con uno o dos usuarios el desglose delataría el volumen de
«loved» de alguien). Topes y congelación salen de `cache_budget.py`; nada se duplica aquí. Con la tabla
vacía: `measured_at: null` y ceros. Nada de las credenciales viaja: solo si existen.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from melora.identity.permissions import Permission
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.lastfm.cache_budget import (
    CATEGORY_CHARTS,
    CATEGORY_GRAPH,
    CATEGORY_LOVED,
    CATEGORY_PROFILE,
    CATEGORY_QUOTA_BYTES,
    EVICTION_THRESHOLD_BYTES,
    QUOTA_BYTES,
    is_over_quota,
)
from melora.lastfm.cache_usage_reader import CacheUsageReading
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

#: Orden fijo de las categorías compartidas en la respuesta.
_SHARED_CATEGORIES = (CATEGORY_GRAPH, CATEGORY_CHARTS)
_PRIVATE_CATEGORIES = (CATEGORY_LOVED, CATEGORY_PROFILE)


def build_admin_lastfm_cache_router(
    read_usage: Callable[[], Awaitable[CacheUsageReading]],
    is_lastfm_configured: Callable[[], bool],
) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/admin/status/lastfm-cache",
        include_in_schema=False,
        **requires_permission(Permission.SERVER_STATUS_READ),
    )
    async def read_lastfm_cache(request: Request) -> JSONResponse:
        try:
            reading = await read_usage()
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            request_id = request_id_of(request)
            logger.error("admin.status.lastfm_cache: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        by_category = reading.by_category
        measured_at = (
            None
            if reading.measured_at is None
            else reading.measured_at.isoformat().replace("+00:00", "Z")
        )
        return JSONResponse(
            status_code=200,
            content={
                "lastfm_configured": is_lastfm_configured(),
                "measured_at": measured_at,
                "total_bytes": sum(by_category.values()),
                "eviction_threshold_bytes": EVICTION_THRESHOLD_BYTES,
                "quota_bytes": QUOTA_BYTES,
                "shared": [
                    {
                        "category": category,
                        "bytes": by_category.get(category, 0),
                        "quota_bytes": CATEGORY_QUOTA_BYTES[category],
                        "frozen": is_over_quota(category, by_category),
                    }
                    for category in _SHARED_CATEGORIES
                ],
                "private_bytes": sum(by_category.get(category, 0) for category in _PRIVATE_CATEGORIES),
            },
        )

    return router
