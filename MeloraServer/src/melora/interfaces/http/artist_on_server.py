"""Lo que el servidor ya tiene de un artista del catálogo (M10 v2 S4, `m10-v2-design.md` B.5).

Para la sección «On your server» de la página externa de artista: pistas y
álbumes donde el artista es **principal**, solo base de datos.

**Visibilidad.** Un artista oculto no aporta nada (`artist_visible_sql`, igual que
`GET /artists/{id}`). Una pista sale si no está fundida y cumple el filtro de D-150:
audio disponible, o solicitud propia viva del usuario, o fila en alguna página de
álbum (`track_on_album_page_sql`). Es catálogo compartido: no expone actividad ni
propiedad ajena.

**Orden.** Pistas: con audio disponible primero, luego por título normalizado e id.
Álbumes: como la discografía del catálogo (fecha, título, id). Con varios artistas
el orden es global sobre la unión, no artista a artista.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.artist_visibility import artist_visible_sql, track_on_album_page_sql
from melora.catalog.queries import AlbumSummary
from melora.interfaces.http.local_track_search import ON_YOUR_SERVER_CONDITION_SQL

MAX_ON_SERVER_TRACKS = 5
MAX_ON_SERVER_ALBUMS = 10

_VISIBLE_TRACK_CONDITION = (
    "t.merged_into_id IS NULL "
    f"AND ({ON_YOUR_SERVER_CONDITION_SQL} OR {track_on_album_page_sql('t.id')}) "
    "AND t.primary_artist_id = ANY(:artist_ids) "
    "AND EXISTS (SELECT 1 FROM artist a WHERE a.id = t.primary_artist_id "
    f"AND {artist_visible_sql('a')})"
)
_TRACKS_SQL = text(
    "SELECT t.id AS track_id FROM track t "
    f"WHERE {_VISIBLE_TRACK_CONDITION} "
    "ORDER BY EXISTS (SELECT 1 FROM track_asset tas JOIN audio_asset aas ON aas.id = tas.asset_id "
    "  WHERE tas.track_id = t.id AND aas.state = 'available') DESC, "
    "t.title_normalized ASC, t.id ASC LIMIT :limit"
)
_TRACK_COUNT_SQL = text(f"SELECT count(*) FROM track t WHERE {_VISIBLE_TRACK_CONDITION}")
_VIDEO_IDS_SQL = text(
    "SELECT track_id, video_id FROM track_recording WHERE track_id = ANY(:track_ids)"
)
_ALBUMS_SQL = text(
    "SELECT al.id, al.title, al.release_date, al.release_type, al.edition, al.total_tracks "
    "FROM album al JOIN artist a ON a.id = al.primary_artist_id "
    f"WHERE al.primary_artist_id = ANY(:artist_ids) AND {artist_visible_sql('a')} "
    "ORDER BY al.release_date ASC NULLS LAST, al.title_normalized ASC, al.id ASC LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class ArtistOnServer:
    track_ids: list[UUID]
    albums: list[AlbumSummary]
    total_tracks: int
    #: `track_id` -> `track_recording.video_id` confirmado; falta la pista sin mapeo.
    video_ids: dict[UUID, str] = field(default_factory=dict)


async def load_artist_on_server(
    connection: AsyncConnection, *, user_id: UUID, artist_ids: list[UUID]
) -> ArtistOnServer:
    if not artist_ids:
        return ArtistOnServer(track_ids=[], albums=[], total_tracks=0)
    params = {"artist_ids": artist_ids, "user_id": user_id}
    track_ids = [
        row.track_id
        for row in await connection.execute(_TRACKS_SQL, {**params, "limit": MAX_ON_SERVER_TRACKS})
    ]
    video_ids = (
        {
            row.track_id: row.video_id
            for row in await connection.execute(_VIDEO_IDS_SQL, {"track_ids": track_ids})
        }
        if track_ids
        else {}
    )
    total_tracks = int(await connection.scalar(_TRACK_COUNT_SQL, params) or 0)
    albums = [
        AlbumSummary(
            id=row.id,
            title=row.title,
            release_date=row.release_date,
            release_type=row.release_type,
            edition=row.edition,
            total_tracks=row.total_tracks,
        )
        for row in await connection.execute(
            _ALBUMS_SQL, {"artist_ids": artist_ids, "limit": MAX_ON_SERVER_ALBUMS}
        )
    ]
    return ArtistOnServer(
        track_ids=track_ids, albums=albums, total_tracks=total_tracks, video_ids=video_ids
    )
