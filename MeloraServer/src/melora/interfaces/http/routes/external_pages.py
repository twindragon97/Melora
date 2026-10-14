"""`GET /api/v1/external/albums/{browse_id}` (M7 S21, `m7-search.md` §3.1.1).

La página de un álbum que aún no es del servidor. Solo lectura: no escribe en el
catálogo ni en la auditoría. Solo exige sesión (`requires_session_only`).

**`browse_id`.** Es entrada no confiable que acaba en el proveedor: se valida aquí
con la regla del propio proveedor (`is_album_browse_id`) y, fuera de forma, es 422
**sin llamar al proveedor ni gastar cupo**.

**Sin 404.** Álbum inexistente, proveedor caído o respuesta rota son lo mismo:
200 con `external.status = "unavailable"`, `album: null` y `tracks: []`. Con el
límite por usuario lleno, 200 con `rate_limited`, nunca 429. El limitador es el
de la búsqueda (la misma instancia de `ExternalSearchService`).

**Pistas.** Pasan por el filtro único de S13 (`split_external_tracks`): las que ya
son del servidor salen como fila de pista del catálogo, el resto como fila
externa, siempre en el orden del proveedor y cada `video_id` una sola vez.

**Conexiones (§4.3 punto 8).** Primero el proveedor, sin conexión; después una
conexión corta para cruzar y componer.

**Privacidad.** Ningún registro lleva el `browse_id`.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.external_search import (
    ExternalSearchService,
    ExternalStatus,
    FetchedAlbum,
)
from melora.interfaces.http.external_track_filter import (
    ExternalTrackRow,
    split_external_tracks,
)
from melora.interfaces.http.local_track_metadata import load_local_track_metadata
from melora.interfaces.http.local_track_search import load_track_projections
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.youtube_music import is_album_browse_id

logger = logging.getLogger(__name__)


def _external_track_body(track: ExternalTrackRow) -> dict[str, object]:
    return {
        "video_id": track.video_id,
        "title": track.title,
        "artists": list(track.artists),
        "album_title": track.album_title,
        "duration_ms": track.duration_ms,
        "explicit": track.explicit,
    }


def _empty_body(status: ExternalStatus) -> dict[str, object]:
    return {"album": None, "tracks": [], "external": {"status": status.value}}


async def _compose_tracks(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    session: AuthenticatedSession,
    fetched: FetchedAlbum,
) -> list[dict[str, object]]:
    """Una conexión corta: cruza con el catálogo y compone en el orden del proveedor."""
    assert fetched.album is not None
    async with engine.connect() as connection:
        split = await split_external_tracks(
            connection, user_id=session.user_id, candidates=fetched.album.tracks
        )
        catalog_track_ids = [match.track_id for match in split.catalog]
        metadata = await load_local_track_metadata(connection, catalog_track_ids)
        projections = await load_track_projections(
            connection, user_id=session.user_id, track_ids=catalog_track_ids
        )

    permissions: frozenset[Permission] = frozenset()
    if metadata:
        permissions = (await permission_store.load(session.user_id, Role(session.role))).permissions

    catalog_by_video_id = {match.video_id: match.track_id for match in split.catalog}
    external_by_video_id = {row.video_id: row for row in split.external}
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    for candidate in fetched.album.tracks:
        video_id = candidate.video_id
        if video_id in seen:
            continue
        position = len(rows) + 1
        track_id = catalog_by_video_id.get(video_id)
        if track_id is not None:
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
                    item_id=f"external-album-{position}",
                    position=position,
                )
            )
        elif video_id in external_by_video_id:
            rows.append(_external_track_body(external_by_video_id[video_id]))
        else:
            continue
        seen.add(video_id)
    return rows


def build_external_pages_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    external_search: ExternalSearchService,
) -> APIRouter:
    """`external_search` es la misma instancia que usa la búsqueda: el cupo es uno."""
    router = APIRouter()

    @router.get(
        "/api/v1/external/albums/{browse_id}",
        include_in_schema=False,
        **requires_session_only(),
    )
    async def get_external_album(
        browse_id: str,
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        if not is_album_browse_id(browse_id):
            return problem_response(
                status_code=422,
                title="Solicitud no válida",
                code="validation_error",
                detail="El identificador del álbum no tiene un formato válido.",
                request_id=request_id,
            )

        fetched = await external_search.fetch_album(user_id=session.user_id, browse_id=browse_id)
        if fetched.album is None:
            return JSONResponse(status_code=200, content=_empty_body(fetched.status))

        try:
            tracks = await _compose_tracks(engine, permission_store, session, fetched)
        except UnknownUserError:
            logger.warning("external album: la cuenta ya no existe (request_id=%s)", request_id)
            return problem_response(
                status_code=401,
                title="No autenticado",
                code="auth.session_revoked",
                detail="La sesión ha terminado.",
                request_id=request_id,
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("external album: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        album = fetched.album
        return JSONResponse(
            status_code=200,
            content={
                "album": {
                    "browse_id": album.browse_id,
                    "title": album.title,
                    "artists": [artist.name for artist in album.artists],
                    "year": album.year,
                },
                "tracks": tracks,
                "external": {"status": fetched.status.value},
            },
        )

    return router
