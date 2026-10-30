"""`GET /api/v1/me/integrations/lastfm/scrobbles/recent` (M22 S12b, `m22-scrobbling.md` §2.2).

Solo sesión de usuario; el `user_id` es el de la sesión. Las filas se componen con
`local_track_row`, igual que el historial, así que la disponibilidad es la del usuario que mira.
Una escucha cuya pista ya no tiene metadatos se omite en lugar de dar un 500.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.data.versioned_read import versioned_read
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artwork_serving import ArtworkServing, touch_task_of
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.local_track_metadata import load_local_track_metadata
from melora.interfaces.http.local_track_search import load_track_projections
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.interfaces.http.routes.lastfm_link import LASTFM_PATH
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.lastfm.recent_accepted import list_recent_accepted
from melora.library.like_store import load_user_states
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.timestamps import format_contract_timestamp

logger = logging.getLogger(__name__)

_PATH = LASTFM_PATH + "/scrobbles/recent"


def build_lastfm_recent_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    *,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    router = APIRouter()

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_recent_scrobbles(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with versioned_read(engine, user_id=session.user_id) as (connection, _version):
                listens = await list_recent_accepted(connection, session.user_id)
                track_ids = list(dict.fromkeys(listen.track_id for listen in listens))
                projections = await load_track_projections(
                    connection,
                    user_id=session.user_id,
                    track_ids=track_ids,
                    progress_cache=progress_cache_of(request),
                )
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
        except UnknownUserError:
            return problem_response(
                status_code=401,
                title="No autenticado",
                code="auth.session_revoked",
                detail="La sesión ha terminado.",
                request_id=request_id,
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("lastfm_recent: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        items: list[dict[str, object]] = []
        for listen in listens:
            track = metadata.get(listen.track_id)
            if track is None:
                continue
            projection = projections[listen.track_id]
            items.append(
                {
                    "listen_id": str(listen.listen_id),
                    "played_at": format_contract_timestamp(listen.played_at),
                    "row": local_track_row(
                        track,
                        availability=projection.availability,
                        audio=projection.audio,
                        permissions=permissions,
                        item_id=str(listen.listen_id),
                        position=len(items) + 1,
                        user_state=user_states[listen.track_id],
                        has_own_active_job=projection.has_own_active_job,
                        can_reprioritize_own=projection.can_reprioritize_own,
                        download_progress=projection.download_progress,
                        artwork=request_artwork,
                    ),
                }
            )
        return JSONResponse(
            status_code=200,
            content={"items": items},
            background=touch_task_of(artwork, request_artwork),
        )

    return router
