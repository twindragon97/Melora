"""Búsqueda local de artistas y álbumes (M7 S12, ADR-0020 §3.1.2 y §3.4).

Misma mecánica que `local_track_search` (S11): la consulta se normaliza una sola
vez con `normalize_v1`, se compara con `<%` y se puntúa con `word_similarity()`
contra `artist.name_normalized` / `album.title_normalized`, con `immutable_unaccent`
(`0018`) en los dos lados porque `normalize_v1` conserva los acentos (GIN de `0018`), y el
orden es `score DESC, id ASC` -- nunca actividad de nadie. El endpoint es S14;
esto son solo funciones de consulta, y la conexión la abre el llamador.

**Artistas.** Salen solo los visibles según `artist_visible_sql` (S10), que es el
único sitio de esa regla. Un artista creado por una búsqueda y sin audio queda
oculto igual que en Catalogue.

**Álbumes.** No hay filtro de visibilidad: RS no crea álbumes (ADR-0020 §1.1),
así que todo álbum existe por siembra o importación y es visible. `album` no
tiene `merged_into_id` (solo `track` lo tiene), así que tampoco hay nada que
excluir por fusión.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.artist_visibility import artist_visible_sql
from melora.catalog.normalization import normalize_v1
from melora.interfaces.http.local_track_search import MAX_LOCAL_TRACK_LIMIT

MAX_LOCAL_CATALOG_LIMIT = MAX_LOCAL_TRACK_LIMIT

_LOCAL_ARTIST_SEARCH_SQL = text(
    "SELECT ar.id, ar.name, ar.disambiguation, "
    "word_similarity(immutable_unaccent(:q), immutable_unaccent(ar.name_normalized)) "
    "AS similarity "
    "FROM artist ar "
    f"WHERE immutable_unaccent(:q) <% immutable_unaccent(ar.name_normalized) AND {artist_visible_sql('ar')} "
    "ORDER BY similarity DESC, ar.id ASC "
    "LIMIT :limit"
)

_LOCAL_ALBUM_SEARCH_SQL = text(
    "SELECT al.id, al.title, al.primary_artist_id, ar.name AS primary_artist_name, "
    "al.release_date, al.release_type, al.edition, al.total_tracks, "
    "word_similarity(immutable_unaccent(:q), immutable_unaccent(al.title_normalized)) "
    "AS similarity "
    "FROM album al JOIN artist ar ON ar.id = al.primary_artist_id "
    "WHERE immutable_unaccent(:q) <% immutable_unaccent(al.title_normalized) "
    "ORDER BY similarity DESC, al.id ASC "
    "LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class LocalArtistHit:
    """Campos de `ArtistSummary` (`catalog/queries.py`) más la puntuación."""

    id: UUID
    name: str
    disambiguation: str | None
    similarity: float


@dataclass(frozen=True, slots=True)
class LocalAlbumHit:
    """Campos de `AlbumSummary` más el artista principal y la puntuación."""

    id: UUID
    title: str
    primary_artist_id: UUID
    primary_artist_name: str
    release_date: date | None
    release_type: str
    edition: str
    total_tracks: int | None
    similarity: float


def _prepare(query: str, limit: int) -> dict[str, object] | None:
    normalized_query = normalize_v1(query)
    if not normalized_query:
        return None
    return {
        "q": normalized_query,
        "limit": max(1, min(limit, MAX_LOCAL_CATALOG_LIMIT)),
    }


async def search_local_artists(
    connection: AsyncConnection, *, query: str, limit: int
) -> list[LocalArtistHit]:
    """Artistas visibles que casan con `query`, mejores primero."""
    params = _prepare(query, limit)
    if params is None:
        return []
    rows = (await connection.execute(_LOCAL_ARTIST_SEARCH_SQL, params)).all()
    return [
        LocalArtistHit(
            id=row.id,
            name=row.name,
            disambiguation=row.disambiguation,
            similarity=float(row.similarity),
        )
        for row in rows
    ]


async def search_local_albums(
    connection: AsyncConnection, *, query: str, limit: int
) -> list[LocalAlbumHit]:
    """Álbumes que casan con `query`, mejores primero."""
    params = _prepare(query, limit)
    if params is None:
        return []
    rows = (await connection.execute(_LOCAL_ALBUM_SEARCH_SQL, params)).all()
    return [
        LocalAlbumHit(
            id=row.id,
            title=row.title,
            primary_artist_id=row.primary_artist_id,
            primary_artist_name=row.primary_artist_name,
            release_date=row.release_date,
            release_type=row.release_type,
            edition=row.edition,
            total_tracks=row.total_tracks,
            similarity=float(row.similarity),
        )
        for row in rows
    ]
