"""`POST /api/v1/admin/providers/{provider_id}/test` (M24b S4, `m24b-instance.md` §2.4).

Exige `server.maintenance.run`, sin reautenticación: no cambia configuración. No guarda ni audita nada
(D-359.3): solo un log estructurado con proveedor, resultado, motivo y latencia. Un proveedor caído no es un 5xx:
el Test funcionó y su resultado es `failed`. La respuesta nunca lleva URL, cuerpo del proveedor ni secretos.

Límite: un Test por proveedor cada 60 s en toda la instancia. `api` es un solo proceso de uvicorn (sin
`workers`, `api_entrypoint.py`), así que el limitador vive en memoria. La ventana empieza al entrar la petición.

Last.fm es la pieza S5: sin sonda registrada responde `not_run / not_configured` si no hay credenciales y `404`
si las hay (S5 registra su sonda en `probes["lastfm"]`).
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from melora.identity.permissions import Permission
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.provider_probes import ProbeOutcome
from melora.interfaces.http.provider_status_reader import ProviderStatusReading
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.routes.admin_providers import active_brake
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

PROVIDER_IDS = ("youtube_music", "spotify_import", "lastfm")
TEST_WINDOW_SECONDS = 60.0
TEST_TIMEOUT_SECONDS = 10.0

Probe = Callable[[], Awaitable[ProbeOutcome]]


class ProviderTestLimiter:
    """Un Test por proveedor y ventana, para toda la instancia. Sin esperas entre la comprobación y el registro."""

    def __init__(self, window_seconds: float = TEST_WINDOW_SECONDS) -> None:
        self._window_seconds = window_seconds
        self._started_at: dict[str, float] = {}

    def try_start(self, provider_id: str, entered_at: float) -> float | None:
        """`None` si el Test puede empezar (y queda registrado); si no, los segundos que faltan."""
        previous = self._started_at.get(provider_id)
        if previous is not None and entered_at - previous < self._window_seconds:
            return self._window_seconds - (entered_at - previous)
        self._started_at[provider_id] = entered_at
        return None


def _body(
    provider_id: str, result: str, reason: str | None, latency_ms: int | None, checked_at: datetime
) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "provider": provider_id,
            "result": result,
            "reason": reason,
            "latency_ms": latency_ms,
            "checked_at": checked_at.isoformat().replace("+00:00", "Z"),
        },
    )


def build_admin_provider_test_router(
    read_status: Callable[[], Awaitable[ProviderStatusReading]],
    probes: dict[str, Probe],
    is_lastfm_configured: Callable[[], bool],
    limiter: ProviderTestLimiter | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    monotonic: Callable[[], float] = time.monotonic,
    timeout_seconds: float = TEST_TIMEOUT_SECONDS,
) -> APIRouter:
    router = APIRouter()
    window = limiter or ProviderTestLimiter()

    def not_found(request: Request) -> JSONResponse:
        return problem_response(
            status_code=404,
            title="No encontrado",
            code="not_found",
            detail="Proveedor desconocido.",
            request_id=request_id_of(request),
        )

    @router.post(
        "/api/v1/admin/providers/{provider_id}/test",
        include_in_schema=False,
        **requires_permission(Permission.SERVER_MAINTENANCE_RUN),
    )
    async def test_provider(provider_id: str, request: Request) -> JSONResponse:
        entered_at = monotonic()
        if provider_id not in PROVIDER_IDS:
            return not_found(request)

        if provider_id == "lastfm" and "lastfm" not in probes:
            if is_lastfm_configured():
                return not_found(request)
            return _body(provider_id, "not_run", "not_configured", None, now())

        if provider_id == "youtube_music":
            try:
                reading = await read_status()
            except (OSError, SQLAlchemyError, DatabaseUnavailableError):
                request_id = request_id_of(request)
                logger.error("admin.provider_test: estado no disponible (request_id=%s)", request_id)
                return database_unavailable_response(request_id)
            if active_brake(reading, now()) is not None:
                logger.info("admin.provider_test provider=%s result=not_run reason=brake_active", provider_id)
                return _body(provider_id, "not_run", "brake_active", None, now())

        retry_in = window.try_start(provider_id, entered_at)
        if retry_in is not None:
            retry_after_s = math.ceil(retry_in)
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="provider_test.rate_limited",
                detail="Ya hay un Test reciente de este proveedor.",
                request_id=request_id_of(request),
                retry_after_s=retry_after_s,
            )
            response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
            return response

        try:
            outcome = await asyncio.wait_for(probes[provider_id](), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            outcome = ProbeOutcome("failed", "timeout")
        except Exception as error:  # noqa: BLE001 - un Test nunca es un 5xx; solo el tipo, sin mensaje
            logger.warning("admin.provider_test provider=%s fallo inesperado (%s)", provider_id, type(error).__name__)
            outcome = ProbeOutcome("failed", "unexpected_response")
        latency_ms = round((monotonic() - entered_at) * 1000)
        logger.info(
            "admin.provider_test provider=%s result=%s reason=%s latency_ms=%d",
            provider_id,
            outcome.result,
            outcome.reason,
            latency_ms,
        )
        return _body(provider_id, outcome.result, outcome.reason, latency_ms, now())

    return router
