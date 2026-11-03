"""`GET /api/v1/me/recommendations/home` (M23b S15, generation §8).

Sólo lectura y sólo del usuario de la sesión. Las filas de Quick picks son las de playlist, historial y
catálogo (`local_track_row`); las tarjetas de «Because you played» son las de álbum del catálogo
(`album_summary_body`, la de la discografía de un artista). Sin datos, `quick_picks` va vacío y
`because_you_played` a `null`.

**Privacidad.** Ningún registro lleva ids de pista ni de álbum.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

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
from melora.interfaces.http.routes.catalog import album_summary_body
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.library.like_store import load_user_states
from melora.personalization.because import BECAUSE_NEW_DAYS
from melora.personalization.recommendation_reading import (
    read_because_you_played,
    read_quick_pick_track_ids,
)
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/recommendations/home"
#: Espacio de nombres de los `item_id` de las filas: una pista no se repite en Quick picks, pero el id
#: de una fila no debe coincidir con el de ninguna otra lista.
_ITEM_ID_NAMESPACE = uuid.UUID("2b7d1f64-3c0e-4f0a-9a57-8d3e5c1a6b22")


def _is_new(seed_changed_at: datetime, now: datetime) -> bool:
    return now - seed_changed_at < timedelta(days=BECAUSE_NEW_DAYS)


def build_recommendations_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    *,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    router = APIRouter()

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_home_recommendations(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                track_ids = await read_quick_pick_track_ids(connection, session.user_id)
                because = await read_because_you_played(connection, session.user_id)
                metadata = await load_local_track_metadata(connection, track_ids)
                user_states = await load_user_states(connection, session.user_id, track_ids)
            projections = {}
            if track_ids:
                async with versioned_read(engine, user_id=session.user_id) as (connection, _):
                    projections = await load_track_projections(
                        connection,
                        user_id=session.user_id,
                        track_ids=track_ids,
                        progress_cache=progress_cache_of(request),
                    )
            permissions: frozenset[Permission] = frozenset()
            if metadata:
                permissions = (
                    await permission_store.load(session.user_id, Role(session.role))
                ).permissions
            album_ids = [] if because is None else [album.id for album in because.albums]
            request_artwork = (
                None
                if artwork is None
                else await artwork.load(session, track_ids=track_ids, album_ids=album_ids)
            )
        except UnknownUserError:
            logger.warning("recommendations: la cuenta ya no existe (request_id=%s)", request_id)
            return problem_response(
                status_code=401,
                title="No autenticado",
                code="auth.session_revoked",
                detail="La sesión ha terminado.",
                request_id=request_id,
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("recommendations: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        rows: list[dict[str, object]] = []
        for position, track_id in enumerate(track_ids):
            track = metadata.get(track_id)
            if track is None:
                continue
            projection = projections[track_id]
            rows.append(
                local_track_row(
                    track,
                    availability=projection.availability,
                    audio=projection.audio,
                    permissions=permissions,
                    item_id=str(uuid.uuid5(_ITEM_ID_NAMESPACE, f"{session.user_id}:{position}")),
                    position=len(rows) + 1,
                    user_state=user_states[track_id],
                    has_own_active_job=projection.has_own_active_job,
                    can_reprioritize_own=projection.can_reprioritize_own,
                    download_progress=projection.download_progress,
                    artwork=request_artwork,
                )
            )
        because_body: dict[str, object] | None = None
        if because is not None:
            now = datetime.now(timezone.utc)
            because_body = {
                "seed_artist_name": because.seed_artist_name,
                "is_new": _is_new(because.seed_changed_at, now),
                "albums": [
                    album_summary_body(
                        album, None if request_artwork is None else request_artwork.album_artwork(album.id)
                    )
                    for album in because.albums
                ],
            }
        return JSONResponse(
            status_code=200,
            content={"quick_picks": rows, "because_you_played": because_body},
            background=touch_task_of(artwork, request_artwork),
        )

    return router
