"""Lectura de las recomendaciones de Home de un usuario (M23b S15, generation §8). Sólo `SELECT`.

Toda consulta filtra por `user_id`: lo de otro usuario no se ve. Las superficies las escribe el worker
(`recommendation_store`); aquí no se escribe nada.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.queries import AlbumSummary

SURFACE_QUICK_PICKS = "quick_picks"
SURFACE_BECAUSE = "because_you_played"

# Pista **viva** (`COALESCE(merged_into_id, id)`, spec m24d §4.2) y sólo su primera aparición: `recommendation_item`
# no se reescribe al fusionar y la lista puede llevar A y B a la vez. Un solo salto a propósito: 0071 comprime las
# cadenas (`test_chain_is_compressed_to_one_hop`); si apareciera `TrackAlias` (ADR-0001, no implementada) habría
# que revisar este sitio.
_QUICK_PICK_TRACKS = text(
    "SELECT track_id FROM ("
    "SELECT COALESCE(t.merged_into_id, t.id) AS track_id, ri.position, "
    "row_number() OVER (PARTITION BY COALESCE(t.merged_into_id, t.id) ORDER BY ri.position) AS occurrence "
    "FROM recommendation_item ri JOIN track t ON t.id = ri.track_id "
    "WHERE ri.user_id = :user_id AND ri.surface = :surface"
    ") ranked WHERE occurrence = 1 ORDER BY position"
)
_BECAUSE_SEED = text(
    "SELECT seed_artist_name, seed_changed_at FROM recommendation_set "
    "WHERE user_id = :user_id AND surface = :surface"
)
_BECAUSE_ALBUMS = text(
    "SELECT a.id, a.title, a.release_date, a.release_type, a.edition, a.total_tracks "
    "FROM recommendation_item ri JOIN album a ON a.id = ri.album_id "
    "WHERE ri.user_id = :user_id AND ri.surface = :surface ORDER BY ri.position"
)


@dataclass(frozen=True, slots=True)
class BecauseYouPlayed:
    seed_artist_name: str
    seed_changed_at: datetime
    albums: tuple[AlbumSummary, ...]


async def read_quick_pick_track_ids(connection: AsyncConnection, user_id: UUID) -> list[UUID]:
    rows = await connection.execute(_QUICK_PICK_TRACKS, {"user_id": user_id, "surface": SURFACE_QUICK_PICKS})
    return list(rows.scalars().all())


async def read_because_you_played(connection: AsyncConnection, user_id: UUID) -> BecauseYouPlayed | None:
    """`None` si no hay conjunto (sin semilla o sin llegar al mínimo, el worker lo borra)."""
    params = {"user_id": user_id, "surface": SURFACE_BECAUSE}
    seed = (await connection.execute(_BECAUSE_SEED, params)).first()
    if seed is None:
        return None
    rows = await connection.execute(_BECAUSE_ALBUMS, params)
    albums = tuple(
        AlbumSummary(
            id=row.id,
            title=row.title,
            release_date=row.release_date,
            release_type=row.release_type,
            edition=row.edition,
            total_tracks=row.total_tracks,
        )
        for row in rows
    )
    return BecauseYouPlayed(seed.seed_artist_name, seed.seed_changed_at, albums)
