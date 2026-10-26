"""`GET /api/v1/me/history` (M8 S4, `m8-library.md` §2.4.1, D-168).

Solo sesión de usuario: la consulta usa el `user_id` de la sesión, nunca uno de
la URL. `melora/playback` devuelve escuchas; **esta ruta compone** las filas con
la misma función que el catálogo y la búsqueda (`local_track_row`), así que la
disponibilidad es la del usuario que mira (D-83).

**Pista ya no visible.** Una escucha se queda en el historial aunque la pista
haya perdido el audio: sale con su fila y `availability` por usuario
(`not_available` ⇒ sigue D-09, el cliente ofrece descargar). Solo se omite una
escucha cuya pista no tenga metadatos, que la FK `RESTRICT` de `listen.track_id`
hace imposible salvo carrera; omitirla es mejor que un 500.

**Privacidad.** Ningún registro lleva ids de pista ni de escucha.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.data.versioned_read import versioned_read
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing, RequestArtwork, touch_task_of
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.local_track_metadata import (
    LocalTrackMetadata,
    load_local_track_metadata,
)
from melora.interfaces.http.local_track_search import TrackProjection, load_track_projections
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.library.like_store import load_user_states
from melora.library.models import TrackUserState
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.pagination import InvalidCursorError, encode_cursor
from melora.platform.timestamps import format_contract_timestamp
from melora.playback.history_store import (
    DEFAULT_HISTORY_LIMIT,
    MAX_HISTORY_LIMIT,
    HistoryListen,
    list_history,
    window_start,
)

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/history"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def build_history_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    clock: Callable[[], datetime] = _utc_now,
    *,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """`artwork` (M27 S8c): sin él las carátulas de las filas siguen a `null`."""
    router = APIRouter()

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_history(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=MAX_HISTORY_LIMIT)] = DEFAULT_HISTORY_LIMIT,
        cursor: str | None = None,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            # Versión, escuchas, proyecciones y estado en una sola foto (spec m19
            # §1.2); los metadatos, que no dependen del estado de descarga, fuera.
            async with versioned_read(engine, user_id=session.user_id) as (connection, version):
                # `limit + 1` para saber si hay otra página sin una segunda consulta.
                fetched = await list_history(
                    connection,
                    session.user_id,
                    window_start_at=window_start(clock()),
                    cursor=cursor,
                    limit=limit + 1,
                )
                page = fetched[:limit]
                track_ids = list(dict.fromkeys(listen.track_id for listen in page))
                projections = await load_track_projections(
                    connection,
                    user_id=session.user_id,
                    track_ids=track_ids,
                    progress_cache=progress_cache_of(request),
                )
                # Una consulta por página: una pista escuchada varias veces cuenta una vez.
                user_states = await load_user_states(connection, session.user_id, track_ids)
            async with engine.connect() as connection:
                metadata = await load_local_track_metadata(connection, track_ids)
            permissions: frozenset[Permission] = frozenset()
            if metadata:
                permissions = (
                    await permission_store.load(session.user_id, Role(session.role))
                ).permissions
            request_artwork = (
                None if artwork is None else await artwork.load(session, track_ids=track_ids)
            )
        except InvalidCursorError:
            return problem_response(
                status_code=422,
                title="Solicitud no válida",
                code="validation_error",
                detail="El cursor de paginación no es válido.",
                request_id=request_id,
            )
        except UnknownUserError:
            logger.warning("history: la cuenta ya no existe (request_id=%s)", request_id)
            return problem_response(
                status_code=401,
                title="No autenticado",
                code="auth.session_revoked",
                detail="La sesión ha terminado.",
                request_id=request_id,
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("history: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        items = _items(page, metadata, projections, permissions, user_states, request_artwork)
        next_cursor = (
            encode_cursor(page[-1].started_at, page[-1].listen_id)
            if len(fetched) > limit
            else None
        )
        return JSONResponse(
            status_code=200,
            content={"version": version, "items": items, "next_cursor": next_cursor},
            background=touch_task_of(artwork, request_artwork),
        )

    return router


def _items(
    page: list[HistoryListen],
    metadata: dict[UUID, LocalTrackMetadata],
    projections: dict[UUID, TrackProjection],
    permissions: frozenset[Permission],
    user_states: dict[UUID, TrackUserState],
    artwork: RequestArtwork | None = None,
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for listen in page:
        track = metadata.get(listen.track_id)
        if track is None:
            continue
        projection = projections[listen.track_id]
        items.append(
            {
                "listen_id": str(listen.listen_id),
                "played_at": format_contract_timestamp(listen.started_at),
                "context": {"kind": listen.context_kind, "id": listen.context_id},
                "row": local_track_row(
                    track,
                    availability=projection.availability,
                    audio=projection.audio,
                    permissions=permissions,
                    # ADR-0011 §10.1 / spec: `item_id` de la fila = `listen_id`.
                    item_id=str(listen.listen_id),
                    position=len(items) + 1,
                    # Indexado, no `.get`: una pista sin estado debe fallar, no emitir `false`.
                    user_state=user_states[listen.track_id],
                    has_own_active_job=projection.has_own_active_job,
                    can_reprioritize_own=projection.can_reprioritize_own,
                    download_progress=projection.download_progress,
                    artwork=artwork,
                ),
            }
        )
    return items
