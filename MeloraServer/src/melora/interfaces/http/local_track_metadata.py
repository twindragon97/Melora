"""Metadatos de las pistas que devuelve la búsqueda local (M7 S14).

`local_track_search.search_local_tracks` (S11) decide qué pistas salen y en qué
orden; no trae título, artistas ni álbum. Esto los trae, en tres consultas por
lote (nunca una por fila), para que `routes/search.py` pinte **la misma fila de
pista que el catálogo de M6** (`track_row.track_object_body`).

Todo lo que lee es catálogo compartido: ningún dato de este módulo depende de
quién busca.

**Álbum de una pista.** `album_track` es N:M (ADR-0001 §2): una grabación puede
estar en el álbum original y en un recopilatorio. La fila de pista lleva un solo
álbum, así que se elige de forma determinista: el de fecha de lanzamiento más
antigua (los sin fecha, al final) y, a igualdad, el de menor `id`. Una pista que
no está en ningún álbum sale igualmente, con `album_id`/`album_title` a `None`
(ADR-0020 §1.1: las altas desde la búsqueda nunca tienen `album_track`).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.availability import TrackAvailability, load_track_availability
from melora.platform.errors import DatabaseUnavailableError

_SELECT_TRACKS_SQL = text(
    "SELECT t.id, t.title, t.duration_ms_canonical, t.version_type, t.explicitness, "
    "t.version_label, t.remaster_year, t.is_official_audio, t.variant_key, "
    "alb.id AS album_id, alb.title AS album_title "
    "FROM track t "
    "LEFT JOIN LATERAL ("
    "  SELECT al.id, al.title FROM album_track at JOIN album al ON al.id = at.album_id "
    "  WHERE at.track_id = t.id "
    "  ORDER BY al.release_date ASC NULLS LAST, al.id ASC LIMIT 1"
    ") alb ON TRUE "
    "WHERE t.id IN :track_ids"
).bindparams(bindparam("track_ids", expanding=True))

_SELECT_TRACK_ARTISTS_SQL = text(
    "SELECT ta.track_id, ta.artist_id, ar.name, ta.role, ta.position "
    "FROM track_artist ta JOIN artist ar ON ar.id = ta.artist_id "
    "WHERE ta.track_id IN :track_ids "
    "ORDER BY ta.track_id ASC, ta.position ASC"
).bindparams(bindparam("track_ids", expanding=True))


@dataclass(frozen=True, slots=True)
class LocalTrackMetadata:
    track_id: UUID
    title: str
    duration_ms: int
    variant: dict[str, object]
    variant_key: str
    album_id: UUID | None
    album_title: str | None
    artists: tuple[dict[str, object], ...]
    shared_availability: TrackAvailability


async def load_local_track_metadata(
    connection: AsyncConnection, track_ids: Sequence[UUID]
) -> dict[UUID, LocalTrackMetadata]:
    """`track_id -> metadatos` de cada pista (álbum opcional); vacío si no hay ids."""
    if not track_ids:
        return {}
    try:
        track_rows = (
            await connection.execute(_SELECT_TRACKS_SQL, {"track_ids": list(track_ids)})
        ).mappings().all()
        artist_rows = (
            await connection.execute(_SELECT_TRACK_ARTISTS_SQL, {"track_ids": list(track_ids)})
        ).mappings().all()
        shared_availability = await load_track_availability(connection, list(track_ids))
    except SQLAlchemyError as exc:
        raise DatabaseUnavailableError(
            "No se pudieron leer los metadatos de la búsqueda: la base de datos no respondió."
        ) from exc

    artists_by_track: dict[UUID, list[dict[str, object]]] = defaultdict(list)
    for row in artist_rows:
        artists_by_track[row["track_id"]].append(
            {
                "artist_id": str(row["artist_id"]),
                "name": row["name"],
                "role": row["role"],
                "position": row["position"],
            }
        )

    return {
        row["id"]: LocalTrackMetadata(
            track_id=row["id"],
            title=row["title"],
            duration_ms=row["duration_ms_canonical"],
            variant={
                "version_type": row["version_type"],
                "explicitness": row["explicitness"],
                "version_label": row["version_label"],
                "remaster_year": row["remaster_year"],
                "is_official_audio": row["is_official_audio"],
            },
            variant_key=row["variant_key"],
            album_id=row["album_id"],
            album_title=row["album_title"],
            artists=tuple(artists_by_track.get(row["id"], ())),
            shared_availability=shared_availability.get(
                row["id"], TrackAvailability.METADATA_ONLY
            ),
        )
        for row in track_rows
    }
