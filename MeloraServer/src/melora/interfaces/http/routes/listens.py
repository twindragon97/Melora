"""`POST /api/v1/me/listens`.

Solo sesión de usuario: el `user_id` sale de la sesión, nunca del cuerpo. Cada
ítem pasa por `validate_listen` (puro) y, si pasa, por `record_listen`; todo el
lote va en **una** transacción. La ruta no tiene SQL.

**Privacidad.** Una escucha es `UserPrivateState`: ningún registro lleva ids de
pista ni de escucha, y no hay `audit_event`.

**Cuerpo.** El tope de 64 KiB es el global de `RequestBodyLimitMiddleware`,
que corta con 413 antes de que esta ruta lea nada; 50 ítems caben de sobra.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition.store import resolve_live_track_ids
from melora.catalog.artist_identity import resolve_live_artist_ids
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.listen_visibility import (
    context_visible_to_user,
    is_track_visible_to_user,
)
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.search import database_unavailable_response, request_id_of
from melora.lastfm.scrobble_enqueue import ScrobbleEnqueuer
from melora.platform.config import load_scrobble_enqueue_window_days
from melora.platform.errors import DatabaseUnavailableError
from melora.playback.listen_store import bring_readiness_forward, record_listen
from melora.playback.models import (
    IncomingListen,
    ListenContext,
    ListenOutcome,
    ListenStatus,
    RejectionReason,
)
from melora.playback.rules import ListenWindow, validate_listen

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/listens"
MAX_ITEMS = 50
# Los enteros de la columna son `integer`: más grande sería un 500, no un 422.
_MAX_INT32 = 2_147_483_647
_MAX_CONTEXT_REF_LENGTH = 64
_MAX_CONTEXT_TITLE_LENGTH = 2_000


class ListenContextBody(BaseModel):
    model_config = {"extra": "forbid"}

    # `str` y no enum: un `kind` desconocido es `invalid_context` por ítem (200),
    # no un 422 del lote entero.
    kind: str = Field(max_length=32)
    id: str | None = Field(default=None, max_length=_MAX_CONTEXT_REF_LENGTH)
    # Solo `external_album`. Un título de más de 500 es `invalid_context` por ítem;
    # el tope de aquí solo evita cuerpos desmesurados.
    title: str | None = Field(default=None, max_length=_MAX_CONTEXT_TITLE_LENGTH)


class ListenItemBody(BaseModel):
    model_config = {"extra": "forbid"}

    client_listen_id: UUID
    track_id: UUID
    # El contrato pide zona (`Z`): una hora sin zona la leería asyncpg como hora
    # local del proceso, así que se rechaza con 422 en vez de adivinarla.
    started_at: AwareDatetime
    played_ms: int = Field(ge=0, le=_MAX_INT32)
    duration_ms: int = Field(ge=0, le=_MAX_INT32)
    context: ListenContextBody | None = None


class RecordListensBody(BaseModel):
    model_config = {"extra": "forbid"}

    items: list[ListenItemBody] = Field(min_length=1, max_length=MAX_ITEMS)


def _incoming(item: ListenItemBody) -> IncomingListen:
    context = item.context or ListenContextBody(kind="other")
    return IncomingListen(
        client_listen_id=item.client_listen_id,
        track_id=item.track_id,
        started_at=item.started_at,
        played_ms=item.played_ms,
        duration_ms=item.duration_ms,
        context_kind=context.kind,
        context_ref=context.id,
        context_title=context.title,
    )


def _artist_context_id(item: ListenItemBody) -> UUID | None:
    """El artista de un contexto `artist` con id bien formado; cualquier otro caso, None.

    Un id mal formado se deja tal cual: `parse_context` lo rechaza como `invalid_context`.
    """
    if item.context is None or item.context.kind != "artist" or item.context.id is None:
        return None
    try:
        return UUID(item.context.id)
    except ValueError:
        return None


def _result_of(outcome: ListenOutcome) -> dict[str, str]:
    result = {"client_listen_id": str(outcome.client_listen_id), "status": outcome.status.value}
    if outcome.status is ListenStatus.REJECTED and outcome.reason is not None:
        result["reason"] = outcome.reason.value
    return result


async def _record_if_visible(
    connection: AsyncConnection, user_id: UUID, listen: IncomingListen, context: ListenContext
) -> ListenOutcome:
    """Una pista oculta para este usuario es `unknown_track`; un artista oculto, `other`."""
    if not await is_track_visible_to_user(connection, user_id, listen.track_id):
        return ListenOutcome(
            listen.client_listen_id, ListenStatus.REJECTED, RejectionReason.UNKNOWN_TRACK
        )
    context = await context_visible_to_user(connection, context)
    return await record_listen(connection, user_id, listen, context)


def build_listens_router(
    engine: AsyncEngine, rate_limiter: RefreshSessionRateLimiter, window: ListenWindow
) -> APIRouter:
    router = APIRouter()
    enqueue_window_days = load_scrobble_enqueue_window_days()

    @router.post(_PATH, include_in_schema=False, **requires_session_only())
    async def post_listens(
        request: Request,
        body: RecordListensBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        allowed, retry_after_s = rate_limiter.hit(str(session.user_id))
        if not allowed:
            response = problem_response(
                status_code=429,
                title="Demasiadas peticiones",
                code="rate_limited",
                detail="Demasiadas peticiones de escuchas. Inténtalo de nuevo en un momento.",
                request_id=request_id,
                retry_after_s=retry_after_s,
            )
            response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
            return response

        now = datetime.now(timezone.utc)
        results: list[dict[str, str]] = []
        try:
            async with engine.begin() as connection:
                enqueuer = ScrobbleEnqueuer(connection, session.user_id, now, enqueue_window_days)
                # El cliente instalado puede mandar una pista fusionada; se cuenta para la
                # vigente. Una consulta por nivel de salto para todo el lote, no una por ítem.
                live_ids = await resolve_live_track_ids(
                    connection, [item.track_id for item in body.items]
                )
                # Igual con el artista del contexto: `context_visible_to_user` valida la escritura y
                # un artista fusionado es invisible, así que el salto se resuelve aquí, en el borde.
                artist_ids = [
                    artist_id
                    for artist_id in map(_artist_context_id, body.items)
                    if artist_id is not None
                ]
                live_artist_ids = (
                    await resolve_live_artist_ids(connection, artist_ids) if artist_ids else {}
                )
                for item in body.items:
                    listen = replace(_incoming(item), track_id=live_ids[item.track_id])
                    context_artist_id = _artist_context_id(item)
                    if context_artist_id is not None:
                        listen = replace(
                            listen, context_ref=str(live_artist_ids[context_artist_id])
                        )
                    verdict = validate_listen(listen, now, window)
                    if verdict.status is not None:
                        outcome = ListenOutcome(
                            listen.client_listen_id, verdict.status, verdict.reason
                        )
                    else:
                        assert verdict.context is not None
                        outcome = await _record_if_visible(
                            connection, session.user_id, listen, verdict.context
                        )
                        # Misma transacción: si falla, cae también la escucha.
                        await enqueuer.enqueue(listen, outcome)
                    results.append(_result_of(outcome))
                # Una vez por petición y en la misma transacción, con el lote ya grabado.
                if any(result["status"] == ListenStatus.RECORDED.value for result in results):
                    await bring_readiness_forward(connection, session.user_id)
        except DatabaseUnavailableError as error:
            # Sólo el mensaje (dice qué id cerró un ciclo de fusión): el de
            # `DatabaseUnavailableError` es propio y no lleva parámetros.
            logger.error("me/listens: %s (request_id=%s)", error, request_id)
            return database_unavailable_response(request_id)
        except (OSError, SQLAlchemyError):
            # `str(SQLAlchemyError)` incluye los parámetros, o sea las escuchas.
            logger.error("me/listens: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(status_code=200, content={"results": results})

    return router
