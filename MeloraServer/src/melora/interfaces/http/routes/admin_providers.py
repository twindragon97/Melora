"""`GET /api/v1/admin/providers`.

Estado de los tres proveedores. Exige `server.status.read`. El servidor da los hechos y el cliente calcula el
chip. El orden es fijo. Sin `failure_reason`, sin ids, sin pistas ni usuarios: solo clases y horas.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from melora.identity.permissions import Permission
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.provider_status_reader import (
    LISTENBRAINZ_CAPABILITIES,
    LastFailure,
    ProviderStatusReading,
)
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.listenbrainz.state_store import failing_capabilities
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat().replace("+00:00", "Z")


def _failure(failure: LastFailure | None) -> dict[str, str] | None:
    return None if failure is None else {"class": failure.failure_class, "at": _iso(failure.at)}


def active_brake(reading: ProviderStatusReading, now: datetime) -> dict[str, object] | None:
    brake = reading.youtube_brake
    if brake is None or brake.level == 0 or brake.until is None or brake.until <= now:
        return None
    return {"level": brake.level, "until": _iso(brake.until), "reason": brake.reason}


def listenbrainz_capability_states(reading: ProviderStatusReading, fallback_now: datetime) -> list[dict[str, str]]:
    """`ok`, `failing` (fallo sostenido) o `unknown` (el worker aún no ha anotado nada) por capacidad."""
    by_capability = {row.capability: row for row in reading.listenbrainz_capabilities}
    failing = failing_capabilities(
        reading.listenbrainz_capabilities, now=reading.database_now or fallback_now
    )
    states = []
    for capability in LISTENBRAINZ_CAPABILITIES:
        if capability in failing:
            state = "failing"
        elif capability in by_capability:
            state = "ok"
        else:
            state = "unknown"
        states.append({"id": capability, "state": state})
    return states


def build_admin_providers_router(
    read_status: Callable[[], Awaitable[ProviderStatusReading]],
    is_lastfm_configured: Callable[[], bool],
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    is_listenbrainz_token_configured: Callable[[], bool] = lambda: False,
) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/admin/providers",
        include_in_schema=False,
        **requires_permission(Permission.SERVER_STATUS_READ),
    )
    async def read_providers(request: Request) -> JSONResponse:
        try:
            reading = await read_status()
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            request_id = request_id_of(request)
            logger.error("admin.providers: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        gate = reading.lastfm_gate
        return JSONResponse(
            status_code=200,
            content={
                "providers": [
                    {
                        "id": "youtube_music",
                        "configuration": "not_required",
                        "last_failure": _failure(reading.youtube_last_failure),
                        "last_success_at": _iso(reading.youtube_last_success_at),
                        "brake": active_brake(reading, now()),
                    },
                    {
                        "id": "spotify_import",
                        "configuration": "not_required",
                        "last_failure": _failure(reading.spotify_last_failure),
                        "last_success_at": _iso(reading.spotify_last_success_at),
                    },
                    {
                        "id": "lastfm",
                        "configuration": "configured" if is_lastfm_configured() else "not_configured",
                        "gate": {
                            "stop_reason": gate.stop_reason,
                            "stopped_at": _iso(gate.stopped_at),
                            "rate_limited_until": _iso(gate.rate_limited_until),
                            "pro_required_since": _iso(gate.pro_required_since),
                        },
                        "links_needing_reconnect": reading.lastfm_links_needing_reconnect,
                    },
                ],
                # Fuera de `providers`: las apps ya instaladas rechazan la lista entera si aparece un id que no conocen.
                "listenbrainz": {
                    "token_configured": is_listenbrainz_token_configured(),
                    "capabilities": listenbrainz_capability_states(reading, now()),
                },
            },
        )

    return router
