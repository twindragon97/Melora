"""Rutas de lectura de playlists (M9 S3, `m9-playlists.md` §2.2).

`GET /api/v1/me/playlists` y `GET /api/v1/me/playlists/{playlist_id}`. Solo
sesión de usuario: el `user_id` sale de la sesión. `melora/library` devuelve
registros; **esta ruta compone** las filas con la misma función que el
catálogo y el historial (`local_track_row`), así que la disponibilidad es la del
usuario que mira (D-83).

Ajena, borrada e inexistente dan el mismo 404 (§2.5). La visibilidad D-150 se
comprobó al añadir (§2.2.2), así que aquí no se vuelve a filtrar: una pista
que estuvo en la playlist sigue saliendo.

Privacidad: ningún registro lleva nombre, descripción ni ids de pista.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_session_only
from melora.interfaces.http.local_track_metadata import (
    LocalTrackMetadata,
    load_local_track_metadata,
)
from melora.interfaces.http.local_track_search import TrackProjection, load_track_projections
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.library.models import PlaylistDetail, PlaylistItemRecord, PlaylistSummary
from melora.library.playlist_store import get_playlist, list_playlists
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/playlists"


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def playlist_summary_body(summary: PlaylistSummary) -> dict[str, object]:
    """Resumen de §2.2.1. `artwork` es `null` en M9."""
    return {
        "id": str(summary.id),
        "name": summary.name,
        "description": summary.description,
        "track_count": summary.track_count,
        "created_at": _timestamp(summary.created_at),
        "updated_at": _timestamp(summary.updated_at),
        "revision": summary.revision,
        "artwork": None,
    }


def playlist_detail_body(
    detail: PlaylistDetail,
    metadata: dict[UUID, LocalTrackMetadata],
    projections: dict[UUID, TrackProjection],
    permissions: frozenset[Permission],
) -> dict[str, object]:
    """Detalle de §2.2.2. Un ítem cuya pista no tiene metadatos se omite (FK
    `RESTRICT` lo hace imposible salvo carrera), mejor que un 500."""
    items: list[dict[str, object]] = []
    total_duration_ms = 0
    for record in detail.items:
        track = metadata.get(record.track_id)
        if track is None:
            continue
        total_duration_ms += track.duration_ms
        items.append(_item_body(record, track, projections[record.track_id], permissions))
    summary = detail.summary
    return {
        "playlist": {**playlist_summary_body(summary), "total_duration_ms": total_duration_ms},
        "track_list": {
            "kind": "playlist",
            "id": str(summary.id),
            "supports_bulk_download": False,
            "revision": summary.revision,
        },
        "items": items,
    }


def _item_body(
    record: PlaylistItemRecord,
    track: LocalTrackMetadata,
    projection: TrackProjection,
    permissions: frozenset[Permission],
) -> dict[str, object]:
    return {
        "item_id": str(record.item_id),
        "added_at": _timestamp(record.added_at),
        "row": local_track_row(
            track,
            availability=projection.availability,
            audio=projection.audio,
            permissions=permissions,
            item_id=str(record.item_id),
            # La fila común es un ordinal 1-based (catálogo, búsqueda, historial); el índice 0-based es solo de `to_index`.
            position=record.position + 1,
        ),
    }


def playlist_list_body(summaries: Sequence[PlaylistSummary]) -> dict[str, object]:
    return {"items": [playlist_summary_body(summary) for summary in summaries]}


def _not_found_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrada",
        code="playlist.not_found",
        detail="La playlist no existe.",
        request_id=request_id,
    )


def build_playlists_router(engine: AsyncEngine, permission_store: PermissionStore) -> APIRouter:
    router = APIRouter()

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_playlists(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        try:
            async with engine.connect() as connection:
                summaries = await list_playlists(connection, session.user_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible")
            return database_unavailable_response(request_id_of(request))
        return JSONResponse(status_code=200, content=playlist_list_body(summaries))

    @router.get(_PATH + "/{playlist_id}", include_in_schema=False, **requires_session_only())
    async def get_playlist_detail(
        request: Request,
        playlist_id: UUID,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                detail = await get_playlist(connection, session.user_id, playlist_id)
                if detail is None:
                    return _not_found_response(request_id)
                track_ids = list(dict.fromkeys(item.track_id for item in detail.items))
                metadata = await load_local_track_metadata(connection, track_ids)
                projections = await load_track_projections(
                    connection, user_id=session.user_id, track_ids=track_ids
                )
            permissions: frozenset[Permission] = frozenset()
            if metadata:
                permissions = (
                    await permission_store.load(session.user_id, Role(session.role))
                ).permissions
        except UnknownUserError:
            logger.warning("playlists: la cuenta ya no existe (request_id=%s)", request_id)
            return problem_response(
                status_code=401,
                title="No autenticado",
                code="auth.session_revoked",
                detail="La sesión ha terminado.",
                request_id=request_id,
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("playlists: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)

        body = playlist_detail_body(detail, metadata, projections, permissions)
        return JSONResponse(
            status_code=200,
            content=body,
            headers={"ETag": f'"{detail.summary.revision}"'},
        )

    return router
