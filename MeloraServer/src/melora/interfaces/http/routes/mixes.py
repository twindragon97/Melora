"""`GET /api/v1/me/mixes` y `GET /api/v1/me/mixes/{id}` (M23b S14, generation §8).

Sólo lectura y sólo del usuario de la sesión: el `user_id` sale de la sesión, nunca de la URL.
Un mix de otro usuario y uno inexistente dan el **mismo** `404`. Las filas del detalle son las
de playlist, historial y catálogo (`local_track_row`), así que un job ajeno se ve
`not_available` con Download (D-83). No hay paginación: un mix tiene como máximo 25 pistas.

**Privacidad.** Ningún registro lleva ids de mix ni de pista.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Request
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
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.interfaces.http.routes.search import (
    database_unavailable_response,
    local_track_row,
    request_id_of,
)
from melora.library.like_store import load_user_states
from melora.library.models import TrackUserState
from melora.personalization.mix_reading import MixSummary, get_mix, list_mixes
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.timestamps import format_contract_timestamp

logger = logging.getLogger(__name__)

_PATH = "/api/v1/me/mixes"
#: Espacio de nombres de los `item_id` de las filas: una pista puede repetirse, la posición no.
_ITEM_ID_NAMESPACE = uuid.UUID("5f0c6b0e-8d57-4d0e-9a53-6f3a2f1b7a11")


def mix_summary_body(summary: MixSummary, artwork: RequestArtwork | None) -> dict[str, object]:
    return {
        "id": str(summary.id),
        "kind": summary.kind,
        "slot": summary.slot,
        "generated_at": format_contract_timestamp(summary.generated_at),
        "item_count": summary.item_count,
        "artist_names": list(summary.artist_names),
        "artwork": [] if artwork is None else artwork.mix_tiles_of(summary.id),
        # Los cuatro, siempre presentes (m23c §5.1): `title` y `seed` valen null, nunca faltan.
        "title": summary.title,
        "seed": None if summary.seed is None else {"kind": summary.seed[0], "name": summary.seed[1]},
        "origin": summary.origin,
        "is_filling": summary.is_filling,
    }


def _item_rows(
    summary: MixSummary,
    track_ids: list[uuid.UUID],
    metadata: dict[uuid.UUID, LocalTrackMetadata],
    projections: dict[uuid.UUID, TrackProjection],
    permissions: frozenset[Permission],
    user_states: dict[uuid.UUID, TrackUserState],
    artwork: RequestArtwork | None,
) -> list[dict[str, object]]:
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
                item_id=str(uuid.uuid5(_ITEM_ID_NAMESPACE, f"{summary.id}:{position}")),
                position=len(rows) + 1,
                # Indexado, no `.get`: una pista sin estado debe fallar, no emitir `false`.
                user_state=user_states[track_id],
                has_own_active_job=projection.has_own_active_job,
                can_reprioritize_own=projection.can_reprioritize_own,
                download_progress=projection.download_progress,
                artwork=artwork,
            )
        )
    return rows


def _not_found_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="mix.not_found",
        detail="El mix no existe.",
        request_id=request_id,
    )


def _session_revoked_response(request_id: str | None) -> JSONResponse:
    return problem_response(
        status_code=401,
        title="No autenticado",
        code="auth.session_revoked",
        detail="La sesión ha terminado.",
        request_id=request_id,
    )


def build_mixes_router(
    engine: AsyncEngine,
    permission_store: PermissionStore,
    *,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """`artwork`: sin él las teselas del mix salen vacías y las carátulas de las filas a `null`."""
    router = APIRouter()

    @router.get(_PATH, include_in_schema=False, **requires_session_only())
    async def get_mixes(
        request: Request, session: AuthenticatedSession = Depends(require_session)
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                summaries = await list_mixes(connection, session.user_id)
            request_artwork = (
                await artwork.load(session, mix_ids=[summary.id for summary in summaries])
                if artwork is not None and summaries
                else None
            )
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("mixes: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200,
            content={"mixes": [mix_summary_body(summary, request_artwork) for summary in summaries]},
            background=touch_task_of(artwork, request_artwork),
        )

    @router.get(_PATH + "/{mix_id}", include_in_schema=False, **requires_session_only())
    async def get_mix_detail(
        request: Request,
        mix_id: uuid.UUID,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = request_id_of(request)
        try:
            async with engine.connect() as connection:
                found = await get_mix(connection, session.user_id, mix_id)
                if found is None:
                    return _not_found_response(request_id)
                summary, track_ids = found
                unique_ids = list(dict.fromkeys(track_ids))
                metadata = await load_local_track_metadata(connection, unique_ids)
                user_states = await load_user_states(connection, session.user_id, unique_ids)
            async with versioned_read(engine, user_id=session.user_id) as (connection, version):
                projections = await load_track_projections(
                    connection,
                    user_id=session.user_id,
                    track_ids=unique_ids,
                    progress_cache=progress_cache_of(request),
                )
            permissions: frozenset[Permission] = frozenset()
            if metadata:
                permissions = (
                    await permission_store.load(session.user_id, Role(session.role))
                ).permissions
            request_artwork = (
                None
                if artwork is None
                else await artwork.load(session, track_ids=unique_ids, mix_ids=[summary.id])
            )
        except UnknownUserError:
            logger.warning("mixes: la cuenta ya no existe (request_id=%s)", request_id)
            return _session_revoked_response(request_id)
        except (OSError, SQLAlchemyError, DatabaseUnavailableError):
            logger.error("mixes: base de datos no disponible (request_id=%s)", request_id)
            return database_unavailable_response(request_id)
        return JSONResponse(
            status_code=200,
            content={
                "version": version,
                **mix_summary_body(summary, request_artwork),
                "generation": summary.generation,
                "items": _item_rows(
                    summary, track_ids, metadata, projections, permissions, user_states, request_artwork
                ),
            },
            background=touch_task_of(artwork, request_artwork),
        )

    return router
