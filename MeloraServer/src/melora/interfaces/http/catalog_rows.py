"""Filas de pista del catálogo compuestas para páginas que no son del catálogo local.

Las comparten la página externa (álbum, artista, género, lookup) y la ficha del
artista del catálogo (`on_your_server`). Vive aparte de las rutas porque
`routes/external_pages.py` ya importa de `routes/catalog.py`: si `catalog.py`
importara de aquel, habría un ciclo entre rutas.

`video_id` es aditivo y sólo de esta composición: `local_track_row` lo comparten
playlists, historial, biblioteca y búsqueda, que no tienen un vídeo concreto.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection

from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.artist_on_server import ArtistOnServer
from melora.interfaces.http.artwork_serving import RequestArtwork
from melora.interfaces.http.local_track_metadata import (
    LocalTrackMetadata,
    load_local_track_metadata,
)
from melora.interfaces.http.local_track_search import TrackProjection, load_track_projections
from melora.interfaces.http.routes.search import local_track_row
from melora.library.like_store import load_user_states
from melora.library.models import TrackUserState
from melora.realtime.progress_cache import ProgressCache


@dataclass(frozen=True, slots=True)
class CatalogRowInputs:
    """Lo que hace falta para pintar filas de pista del catálogo, ya leído."""

    metadata: dict[UUID, LocalTrackMetadata]
    projections: dict[UUID, TrackProjection]
    user_states: dict[UUID, TrackUserState]


async def load_catalog_row_inputs(
    connection: AsyncConnection,
    session: AuthenticatedSession,
    track_ids: list[UUID],
    progress_cache: ProgressCache | None = None,
) -> CatalogRowInputs:
    metadata = await load_local_track_metadata(connection, track_ids)
    projections = await load_track_projections(
        connection, user_id=session.user_id, track_ids=track_ids, progress_cache=progress_cache
    )
    # Una consulta por página, sólo con las pistas del catálogo: las externas no
    # tienen `user_state`.
    user_states = await load_user_states(connection, session.user_id, track_ids)
    return CatalogRowInputs(metadata, projections, user_states)


async def row_permissions(
    permission_store: PermissionStore, session: AuthenticatedSession, inputs: CatalogRowInputs
) -> frozenset[Permission]:
    if not inputs.metadata:
        return frozenset()
    return (await permission_store.load(session.user_id, Role(session.role))).permissions


def catalog_row(
    inputs: CatalogRowInputs,
    permissions: frozenset[Permission],
    track_id: UUID,
    *,
    item_id: str,
    position: int,
    video_id: str | None,
    artwork: RequestArtwork | None = None,
) -> dict[str, object] | None:
    """La fila de pista del catálogo, única para páginas externas, lookup y `on_your_server`.

    Añade `video_id` para que el cliente pueda seguir la descarga por
    `POST /catalog/track-rows/lookup`, que se indexa por vídeo.
    """
    track = inputs.metadata.get(track_id)
    if track is None:
        return None
    projection = inputs.projections[track_id]
    row = local_track_row(
        track,
        availability=projection.availability,
        audio=projection.audio,
        permissions=permissions,
        item_id=item_id,
        position=position,
        # Indexado, no `.get`: una pista sin estado debe fallar, no emitir `false`.
        user_state=inputs.user_states[track_id],
        has_own_active_job=projection.has_own_active_job,
        can_reprioritize_own=projection.can_reprioritize_own,
        download_progress=projection.download_progress,
        artwork=artwork,
    )
    row["video_id"] = video_id
    return row


def on_server_track_rows(
    found: ArtistOnServer,
    inputs: CatalogRowInputs,
    permissions: frozenset[Permission],
    *,
    item_id_prefix: str,
    artwork: RequestArtwork | None = None,
) -> list[dict[str, object]]:
    """Las filas de «On your server»; una pista sin metadatos visibles no sale."""
    rows = [
        catalog_row(
            inputs,
            permissions,
            track_id,
            item_id=f"{item_id_prefix}-{position}",
            position=position,
            video_id=found.video_ids.get(track_id),
            artwork=artwork,
        )
        for position, track_id in enumerate(found.track_ids, start=1)
    ]
    return [row for row in rows if row is not None]
