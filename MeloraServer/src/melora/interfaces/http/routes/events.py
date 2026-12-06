"""`GET /api/v1/events`: el stream SSE de «mis descargas» (M19 S9a/S9b, spec m19 §1.6).

Traduce `realtime.event_stream.supervise_event_stream` a bloques SSE. El token
va en la cabecera `Authorization` (`require_session`), nunca en la URL, y el
`user_id` del suscriptor sale **sólo** de esa sesión.

Cada evento es `event: <tipo>\ndata: <envoltorio compacto>\n\n`, sin `id:`
(spec §2). El latido (`: ping` tras 15 s ocioso) lo inserta FastAPI.

### Admisión (S9b)

`admit_event_stream` corre antes de que empiece el stream y es lo único que
puede contestar con un estado distinto de 200. Aplica los límites del
`StreamRegistry` (1 por sesión desplazando al viejo, 4 por usuario, 200 por
proceso; `503` + `Retry-After: 10`). Es una dependencia con `yield`: el sitio
se libera al terminar la respuesta, también si el generador no llegó a correr, y
**sólo entonces**: un stream que el gobernador ya cerró o desplazó sigue siendo
una conexión abierta mientras el cliente no lea (R13-M2), así que el fin del
stream gobernado no libera nada.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from asyncio import Event
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.routing import APIRoute
from fastapi.sse import EventSourceResponse, ServerSentEvent
from starlette.types import Message, Receive, Scope, Send

from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role, has_permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.authorization import (
    PermissionCheckUnavailableError,
    PermissionDeniedError,
)
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.download_artwork import sign_artwork_changed, sign_downloads_event
from melora.interfaces.http.download_rows import DownloadRowState
from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.event_stream import (
    MIN_TTL_FOR_SNAPSHOT_SECONDS,
    REVALIDATION_INTERVAL_SECONDS,
    StreamFrame,
    StreamLiveness,
    envelope_json,
    supervise_event_stream,
)
from melora.realtime.hub import (
    ARTWORK_CHANGED,
    DOWNLOAD_PROGRESS,
    DOWNLOADS_CHANGED,
    DOWNLOADS_SNAPSHOT,
    HubRegistry,
)
from melora.realtime.stream_registry import (
    MAX_STREAMS_PER_PROCESS,
    MAX_STREAMS_PER_USER,
    EventStreamUnavailableError,
    StreamRegistry,
    StreamTicket,
)


# Plazo de cada escritura hacia el cliente. Dos latidos (15 s): una escritura sana
# vuelve al instante, y un cliente que no lee llena el búfer del socket y se queda
# aquí, reteniendo conexión, sitio en el registro y suscripción al hub.
SSE_WRITE_DEADLINE_SECONDS = 30.0

_CLOSE_FRAMES_SCOPE_KEY = "melora.close_event_frames"

_ROW_FRAME_TYPES = frozenset({DOWNLOADS_SNAPSHOT, DOWNLOADS_CHANGED})
_DOWNLOAD_ONLY_FRAME_TYPES = frozenset({DOWNLOADS_CHANGED, DOWNLOAD_PROGRESS})


async def _can_request_downloads(request: Request, session: AuthenticatedSession) -> bool:
    """Si los permisos efectivos del usuario incluyen `downloads.request`, leídos de la base."""
    store: PermissionStore = request.app.state.permission_store
    try:
        effective = await store.load(session.user_id, Role(session.role))
    except DatabaseUnavailableError as exc:
        raise PermissionCheckUnavailableError from exc
    except UnknownUserError as exc:
        raise PermissionDeniedError(Permission.DOWNLOADS_REQUEST) from exc
    return has_permission(effective.permissions, Permission.DOWNLOADS_REQUEST)


class _DeadlinedStreamRoute(APIRoute):
    """Ruta cuya respuesta escribe con plazo.

    Starlette escribe el cuerpo con el `send` del ASGI, fuera del generador del
    endpoint, así que sólo envolviendo ese `send` se cubre la escritura real. Al
    vencer, la excepción deshace la respuesta (libera el ticket) y aquí se cierra
    además el generador de tramas, que queda parado en su `yield` y es quien da de
    baja la suscripción."""

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        write_timed_out = False

        async def send_with_deadline(message: Message) -> None:
            nonlocal write_timed_out
            try:
                await asyncio.wait_for(send(message), SSE_WRITE_DEADLINE_SECONDS)
            except TimeoutError:
                write_timed_out = True
                raise

        try:
            await super().handle(scope, receive, send_with_deadline)
        except Exception:
            if not write_timed_out:
                raise
        finally:
            close_frames = scope.get(_CLOSE_FRAMES_SCOPE_KEY)
            if close_frames is not None:
                await close_frames()


def _without_downloads(frame: StreamFrame) -> StreamFrame | None:
    """Quita las descargas de una trama para quien no puede pedirlas.

    El cliente espera `hello` y luego una `downloads.snapshot`, así que ésta no se omite: sale
    vacía (con la `version` del hub, que es del propio usuario) y el resto de eventos de
    descargas se descartan. Así el almacén de descargas del cliente queda vacío y consistente
    en vez de esperando una foto que no llega."""
    if frame.type == DOWNLOADS_SNAPSHOT:
        return StreamFrame(
            DOWNLOADS_SNAPSHOT,
            {
                "version": frame.data["version"],
                "rows": [],
                "summary": {state.value: 0 for state in DownloadRowState},
                "bulks": [],
                "paused_by_you": False,
            },
        )
    if frame.type in _DOWNLOAD_ONLY_FRAME_TYPES:
        return None
    return frame


def _signed_for_stream(
    frame: StreamFrame, artwork: ArtworkServing | None, session: AuthenticatedSession
) -> StreamFrame:
    """Copia de la trama con las carátulas firmadas para la sesión del stream.

    El evento del *hub* es el mismo objeto para todos los streams del usuario y es la base
    del delta siguiente, así que nunca se firma en el sitio. Sin llavero el stream sigue:
    las filas salen sin URL y el cliente recurre a la renovación (§1.8).
    """
    if artwork is None or (frame.type not in _ROW_FRAME_TYPES and frame.type != ARTWORK_CHANGED):
        return frame
    try:
        signer = artwork.signer_for(session)
    except DatabaseUnavailableError:
        return frame
    if frame.type == ARTWORK_CHANGED:
        return StreamFrame(frame.type, sign_artwork_changed(frame.data, signer))
    return StreamFrame(frame.type, sign_downloads_event(frame.data, signer))


def build_events_router(
    liveness: StreamLiveness,
    *,
    now: Callable[[], datetime] | None = None,
    revalidation_interval_seconds: float = REVALIDATION_INTERVAL_SECONDS,
    max_streams_per_user: int = MAX_STREAMS_PER_USER,
    max_streams_per_process: int = MAX_STREAMS_PER_PROCESS,
    registry: StreamRegistry | None = None,
    shutdown_event: Event | None = None,
    min_ttl_for_snapshot_seconds: float = MIN_TTL_FOR_SNAPSHOT_SECONDS,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """`now`, el intervalo y los límites se inyectan en las pruebas; en
    producción, los del núcleo.

    `artwork` firma, en cada trama de filas y con la sesión de **este** stream, la URL de
    `display_snapshot.artwork` (M27 S9c). Sin él las filas salen sin URL.

    `registry` lo construye quien necesite verlo desde fuera (`create_app` lo
    deja en `app.state.stream_registry`); `shutdown_event` es el apagado del
    servidor, que cada stream vigila (S9c)."""
    router = APIRouter(route_class=_DeadlinedStreamRoute)
    clock = now or (lambda: datetime.now(timezone.utc))
    # `is None`, no `or`: un registro vacío es falso (`__len__`).
    if registry is None:
        registry = StreamRegistry(
            max_per_user=max_streams_per_user, max_per_process=max_streams_per_process
        )

    async def admit_event_stream(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> AsyncIterator[tuple[HubRegistry, StreamTicket, bool]]:
        """Sin registro de hubs (quien construyó la app no aportó lector) no hay
        stream que dar: `503` en vez de un 200 que se cierra al instante.

        El tercer valor dice si el suscriptor puede ver descargas, evaluado al conectar: al
        cambiar sus permisos el servidor cierra el stream y el cliente lo reabre."""
        runtime = getattr(request.app.state, "realtime", None)
        hubs = None if runtime is None else runtime.hubs
        if hubs is None:
            raise EventStreamUnavailableError("sin registro de hubs")
        # Se admite ANTES de leer los permisos: una revocación comitea antes de su NOTIFY, así
        # que si cae antes del `admit` la lectura la ve, y si cae durante o después el cierre
        # ya encuentra el ticket (`account_closed`) y el stream acaba en `reauthorize_required`.
        # Leer primero dejaba una ventana con el permiso desfasado y el stream invisible al cierre.
        # El `finally` libera el ticket también si la lectura falla (503 o 403).
        ticket = registry.admit(session.session_id, session.user_id)
        try:
            can_see_downloads = await _can_request_downloads(request, session)
            yield hubs, ticket, can_see_downloads
        finally:
            ticket.release()

    # Sólo sesión: `downloads.request` es el único permiso revocable, y quien lo pierde debe
    # conservar el resto del tiempo real (cuenta, biblioteca, importaciones...). Las descargas
    # se filtran en el propio stream.
    @router.get(
        "/api/v1/events",
        include_in_schema=False,
        response_class=EventSourceResponse,
        **requires_session_only(),
    )
    async def events(
        request: Request,
        admitted: tuple[HubRegistry, StreamTicket, bool] = Depends(admit_event_stream),
        session: AuthenticatedSession = Depends(require_session),
    ) -> AsyncIterator[ServerSentEvent]:
        hubs, ticket, can_see_downloads = admitted
        # `require_session` siempre lo rellena; si faltara, se falla cerrado: el
        # stream caduca al instante en vez de vivir sin plazo.
        expires_at = session.access_token_expires_at or clock()
        frames = supervise_event_stream(
            hubs=hubs,
            liveness=liveness,
            user_id=session.user_id,
            session_id=session.session_id,
            can_see_downloads=can_see_downloads,
            access_token_expires_at=expires_at,
            superseded=ticket.superseded,
            shutdown=shutdown_event,
            account_closed=ticket.account_closed,
            now=clock,
            revalidation_interval_seconds=revalidation_interval_seconds,
            min_ttl_for_snapshot_seconds=min_ttl_for_snapshot_seconds,
        )
        request.scope[_CLOSE_FRAMES_SCOPE_KEY] = frames.aclose
        async for frame in frames:
            if not can_see_downloads:
                frame = _without_downloads(frame)
                if frame is None:
                    continue
            yield ServerSentEvent(
                event=frame.type,
                raw_data=envelope_json(_signed_for_stream(frame, artwork, session), clock()),
            )

    return router
