"""Recuentos de la biblioteca de la instancia para `GET /api/v1/server/stats` (M24b S1).

Solo cuentan pistas **con audio** (un `audio_asset` en estado `available`), no las filas de catálogo que
deja la búsqueda: así la cifra no delata qué se ha buscado. Son agregados de instancia, sin usuario.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

_COUNTS_SQL = sa.text(
    """
    WITH available_track AS (
        SELECT DISTINCT ta.track_id
        FROM track_asset ta
        JOIN audio_asset aa ON aa.id = ta.asset_id
        WHERE aa.state = 'available'
    )
    SELECT
        (SELECT COUNT(*) FROM available_track) AS track_count,
        (SELECT COUNT(DISTINCT at.album_id)
         FROM album_track at
         JOIN available_track av ON av.track_id = at.track_id) AS album_count
    """
)


@dataclass(frozen=True)
class LibraryCounts:
    track_count: int
    album_count: int


async def read_library_counts(connection: AsyncConnection) -> LibraryCounts:
    row = (await connection.execute(_COUNTS_SQL)).one()
    return LibraryCounts(track_count=int(row.track_count), album_count=int(row.album_count))
