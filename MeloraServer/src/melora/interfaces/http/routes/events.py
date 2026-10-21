"""`GET /api/v1/events`: el stream SSE de «mis descargas» (M19 S9a, spec m19 §1.6).

Traduce `realtime.event_stream.run_event_stream` a bloques SSE. El token va en
la cabecera `Authorization` (`require_session`), nunca en la URL, y el
`user_id` del suscriptor sale **sólo** de esa sesión.

Cada evento es `event: <tipo>\ndata: <envoltorio compacto>\n\n`, sin `id:`
(spec §2). El latido (`: ping` tras 15 s ocioso) lo inserta FastAPI.

### Punto de extensión de S9b

`admit_event_stream` corre antes de que empiece el stream y es lo único que
puede contestar con un estado distinto de 200 (dentro del generador ya se ha
decidido el 200). Los límites de S9b (1 por sesión desplazando al viejo,
4 por usuario y 200 por proceso con `503` + `Retry-After: 10`) van ahí.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.realtime.event_stream import (
    REVALIDATION_INTERVAL_SECONDS,
    StreamLiveness,
    envelope_json,
    run_event_stream,
)
from melora.realtime.hub import HubRegistry


def admit_event_stream(request: Request) -> HubRegistry:
    """Sin registro de hubs (quien construyó la app no aportó lector) no hay
    stream que dar: `503` en vez de un 200 que se cierra al instante."""
    runtime = getattr(request.app.state, "realtime", None)
    hubs = None if runtime is None else runtime.hubs
    if hubs is None:
        raise HTTPException(status_code=503)
    return hubs


def build_events_router(
    liveness: StreamLiveness,
    *,
    now: Callable[[], datetime] | None = None,
    revalidation_interval_seconds: float = REVALIDATION_INTERVAL_SECONDS,
) -> APIRouter:
    """`now` y el intervalo se inyectan en las pruebas; en producción, los del núcleo."""
    router = APIRouter()
    clock = now or (lambda: datetime.now(timezone.utc))

    @router.get(
        "/api/v1/events",
        include_in_schema=False,
        response_class=EventSourceResponse,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def events(
        hubs: HubRegistry = Depends(admit_event_stream),
        session: AuthenticatedSession = Depends(require_session),
    ) -> AsyncIterator[ServerSentEvent]:
        # `require_session` siempre lo rellena; si faltara, se falla cerrado: el
        # stream caduca al instante en vez de vivir sin plazo.
        expires_at = session.access_token_expires_at or clock()
        async for frame in run_event_stream(
            hubs=hubs,
            liveness=liveness,
            user_id=session.user_id,
            session_id=session.session_id,
            access_token_expires_at=expires_at,
            now=clock,
            revalidation_interval_seconds=revalidation_interval_seconds,
        ):
            yield ServerSentEvent(event=frame.type, raw_data=envelope_json(frame, clock()))

    return router
