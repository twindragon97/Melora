"""`POST /api/v1/admin/providers/{provider_id}/test`.

Exige `server.maintenance.run`, sin reautenticación: no cambia configuración. No guarda ni audita nada:
solo un log estructurado con proveedor, resultado, motivo y latencia. Un proveedor caído no es un 5xx:
el Test funcionó y su resultado es `failed`. La respuesta nunca lleva URL, cuerpo del proveedor ni secretos.

Límite: un Test por proveedor cada 60 s en toda la instancia. `api` es un solo proceso de uvicorn (sin
`workers`, `api_entrypoint.py`), así que el limitador vive en memoria. La ventana empieza al entrar la petición.

Last.fm: sin credenciales `not_run / not_configured`; con parada `not_run / stopped`; con el disyuntor
abierto `not_run / breaker_open`. Ninguno llama ni consume la ventana. «Pro requerido» no es una parada:
la sonda llama igualmente, y con un 33 da `failed / pro_required` (marca la puerta) y con un 200 la limpia.
La sonda escribe en la puerta.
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

PROVIDER_IDS = ("youtube_music", "spotify_import", "lastfm", "listenbrainz")
TEST_WINDOW_SECONDS = 60.0
TEST_TIMEOUT_SECONDS = 10.0
#: Labs tarda 9-15 s por petición y el adaptador tiene sus propios plazos (90 s + 40 s): el Test le deja terminar.
LISTENBRAINZ_ADAPTER_DEADLINE_SECONDS = 130.0
#: Margen sobre el adaptador para la espera del limitador de ritmo, que corre dentro del plazo de la ruta pero fuera
#: del suyo. Con este margen el plazo de la ruta nunca gana al del adaptador en un uso normal.
LISTENBRAINZ_PACER_MARGIN_SECONDS = 60.0
PROVIDER_TIMEOUT_SECONDS = {
    "listenbrainz": LISTENBRAINZ_ADAPTER_DEADLINE_SECONDS + LISTENBRAINZ_PACER_MARGIN_SECONDS
}

Probe = Callable[[], Awaitable[ProbeOutcome]]


class ProviderTestLimiter:
    """Un Test por proveedor y ventana, para toda la instancia. Sin esperas entre la comprobación y el registro.

    Un proveedor con plazo largo se marca «en curso» hasta `finish`: la ventana de 60 s no basta para impedir que
    un segundo Test empiece mientras el primero sigue.
    """

    def __init__(self, window_seconds: float = TEST_WINDOW_SECONDS) -> None:
        self._window_seconds = window_seconds
        self._started_at: dict[str, float] = {}
        self._in_flight: set[str] = set()

    def try_start(self, provider_id: str, entered_at: float, max_duration: float | None = None) -> float | None:
        """`None` si el Test puede empezar (y queda registrado); si no, los segundos que faltan.

        `max_duration` se pasa sólo para proveedores con plazo largo, que quedan en curso hasta `finish`.
        """
        previous = self._started_at.get(provider_id)
        if previous is not None:
            elapsed = entered_at - previous
            remaining_window = max(self._window_seconds - elapsed, 0.0)
            remaining_run = max((max_duration or 0.0) - elapsed, 0.0) if provider_id in self._in_flight else 0.0
            wait = max(remaining_window, remaining_run)
            if wait > 0:
                return wait
        self._started_at[provider_id] = entered_at
        if max_duration is not None:
            self._in_flight.add(provider_id)
        return None

    def finish(self, provider_id: str) -> None:
        self._in_flight.discard(provider_id)


def _body(
    provider_id: str,
    result: str,
    reason: str | None,
    latency_ms: int | None,
    checked_at: datetime,
    token_configured: bool | None = None,
) -> JSONResponse:
    content: dict[str, object] = {
        "provider": provider_id,
        "result": result,
        "reason": reason,
        "latency_ms": latency_ms,
        "checked_at": checked_at.isoformat().replace("+00:00", "Z"),
    }
    if token_configured is not None:
        content["token_configured"] = token_configured
    return JSONResponse(status_code=200, content=content)


def _not_run_reason(provider_id: str, reading: ProviderStatusReading, at: datetime) -> str | None:
    """Motivo por el que el Test no llama: freno de YouTube Music, o parada/disyuntor de Last.fm.

    El disyuntor se lee como en la puerta (`rate_limited_until IS NOT NULL`, sin reloj).
    """
    if provider_id == "youtube_music":
        return "brake_active" if active_brake(reading, at) is not None else None
    if reading.lastfm_gate.stop_reason is not None:
        return "stopped"
    if reading.lastfm_gate.rate_limited_until is not None:
        return "breaker_open"
    return None


def build_admin_provider_test_router(
    read_status: Callable[[], Awaitable[ProviderStatusReading]],
    probes: dict[str, Probe],
    is_lastfm_configured: Callable[[], bool],
    limiter: ProviderTestLimiter | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    monotonic: Callable[[], float] = time.monotonic,
    timeout_seconds: float = TEST_TIMEOUT_SECONDS,
    is_listenbrainz_token_configured: Callable[[], bool] = lambda: False,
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

        if provider_id == "lastfm" and not is_lastfm_configured():
            return _body(provider_id, "not_run", "not_configured", None, now())

        if provider_id in ("youtube_music", "lastfm"):
            try:
                reading = await read_status()
            except (OSError, SQLAlchemyError, DatabaseUnavailableError):
                request_id = request_id_of(request)
                logger.error("admin.provider_test: estado no disponible (request_id=%s)", request_id)
                return database_unavailable_response(request_id)
            not_run_reason = _not_run_reason(provider_id, reading, now())
            if not_run_reason is not None:
                logger.info("admin.provider_test provider=%s result=not_run reason=%s", provider_id, not_run_reason)
                return _body(provider_id, "not_run", not_run_reason, None, now())

        provider_timeout = PROVIDER_TIMEOUT_SECONDS.get(provider_id)
        retry_in = window.try_start(provider_id, entered_at, provider_timeout)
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

        # ListenBrainz tiene un contrato de motivos propio (sin `timeout` ni `unexpected_response`) y siempre dice
        # si hay token: ante un plazo o un fallo inesperado, Labs "no responde como debe".
        is_listenbrainz = provider_id == "listenbrainz"
        try:
            outcome = await asyncio.wait_for(
                probes[provider_id](), timeout=provider_timeout if provider_timeout is not None else timeout_seconds
            )
        except asyncio.TimeoutError:
            outcome = (
                ProbeOutcome("failed", "labs_unavailable", is_listenbrainz_token_configured())
                if is_listenbrainz
                else ProbeOutcome("failed", "timeout")
            )
        except Exception as error:  # noqa: BLE001 - un Test nunca es un 5xx; solo el tipo, sin mensaje
            logger.warning("admin.provider_test provider=%s fallo inesperado (%s)", provider_id, type(error).__name__)
            outcome = (
                ProbeOutcome("failed", "labs_unavailable", is_listenbrainz_token_configured())
                if is_listenbrainz
                else ProbeOutcome("failed", "unexpected_response")
            )
        finally:
            window.finish(provider_id)
        latency_ms = round((monotonic() - entered_at) * 1000)
        logger.info(
            "admin.provider_test provider=%s result=%s reason=%s latency_ms=%d",
            provider_id,
            outcome.result,
            outcome.reason,
            latency_ms,
        )
        return _body(provider_id, outcome.result, outcome.reason, latency_ms, now(), outcome.token_configured)

    return router
