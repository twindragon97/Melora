"""Del nombre de un artista de Melora a su MBID, y la demanda sin usuario de filas de ListenBrainz.

El MBID se busca primero en lo ya aprendido por el grafo (`graph_artist.external_id` de ListenBrainz); si no, en
los vecinos de otros artistas (`graph_similar_artist.similar_external_id`) y en el catálogo (`artist_provider_ref`
de MusicBrainz unido a `artist` por la clave normalizada). Si entre vecinos y catálogo hay dos o más MBID distintos
para la misma clave hay homónimos: no se elige ninguno y el artista no tiene grafo de ListenBrainz. Nunca se rellena ni se busca el MBID por nombre en internet.

Las tablas son compartidas y no llevan usuario: nada de lo que se escribe aquí dice quién lo pidió.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.normalization import NORMALIZER_VERSION

_SELECT_LEARNED = text(
    "SELECT artist_key, external_id FROM graph_artist WHERE provider = 'listenbrainz' "
    "AND artist_key = ANY(CAST(:keys AS text[])) AND external_id IS NOT NULL"
)
_SELECT_NEIGHBOURS = text(
    "SELECT DISTINCT similar_key AS artist_key, similar_external_id AS external_id FROM graph_similar_artist "
    "WHERE provider = 'listenbrainz' AND similar_key = ANY(CAST(:keys AS text[])) "
    "AND similar_external_id IS NOT NULL"
)
_SELECT_CATALOG = text(
    "SELECT artist.name_normalized AS artist_key, ref.external_id FROM artist_provider_ref ref "
    "JOIN artist ON artist.id = ref.artist_id "
    "WHERE ref.provider = 'musicbrainz' AND artist.name_normalized = ANY(CAST(:keys AS text[]))"
)
# Sin tocar lo que ya hay: una fila que el lector ya respondió no vuelve a quedar pendiente.
_INSERT_PENDING_ARTIST = text(
    "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id) "
    "VALUES ('listenbrainz', :artist_key, :artist_name, :version, :external_id) "
    "ON CONFLICT (provider, artist_key) DO NOTHING"
)


def _normalized_mbid(value: str | None) -> str | None:
    """MBID en minúsculas y forma UUID; `None` si no lo es."""
    if value is None:
        return None
    try:
        return str(UUID(value.strip()))
    except ValueError:
        return None


def choose_mbid(learned: str | None, neighbours: Collection[str], catalog: Collection[str]) -> str | None:
    """El MBID propio manda; si no, uno solo entre los de vecinos y catálogo. Con dos o más distintos, `None`.

    Un vecino homónimo de un artista del catálogo con otro MBID no debe unir la semilla al grafo ajeno.
    """
    own = _normalized_mbid(learned)
    if own is not None:
        return own
    distinct = {mbid for mbid in map(_normalized_mbid, [*neighbours, *catalog]) if mbid is not None}
    if len(distinct) != 1:
        return None
    return next(iter(distinct))


async def resolve_mbids(connection: AsyncConnection, artist_keys: Collection[str]) -> dict[str, str]:
    """`artist_key -> MBID` de las claves que tienen uno sin ambigüedad, en tres consultas para todo el lote."""
    keys = sorted(set(artist_keys))
    if not keys:
        return {}
    learned = {
        row["artist_key"]: row["external_id"]
        for row in (await connection.execute(_SELECT_LEARNED, {"keys": keys})).mappings()
    }
    neighbours: dict[str, list[str]] = {}
    for row in (await connection.execute(_SELECT_NEIGHBOURS, {"keys": keys})).mappings():
        neighbours.setdefault(row["artist_key"], []).append(row["external_id"])
    catalog: dict[str, list[str]] = {}
    for row in (await connection.execute(_SELECT_CATALOG, {"keys": keys})).mappings():
        catalog.setdefault(row["artist_key"], []).append(row["external_id"])
    resolved = {key: choose_mbid(learned.get(key), neighbours.get(key, ()), catalog.get(key, ())) for key in keys}
    return {key: mbid for key, mbid in resolved.items() if mbid is not None}


async def request_artist_rows(connection: AsyncConnection, names_by_key: Mapping[str, str]) -> int:
    """Deja pendientes (estados `NULL`) las filas de ListenBrainz que falten para los artistas con MBID.

    Devuelve cuántas claves tenían MBID, no cuántas filas se crearon.
    """
    mbids = await resolve_mbids(connection, names_by_key)
    if mbids:
        await connection.execute(
            _INSERT_PENDING_ARTIST,
            [
                {
                    "artist_key": key,
                    "artist_name": names_by_key[key],
                    "version": NORMALIZER_VERSION,
                    "external_id": mbid,
                }
                for key, mbid in mbids.items()
            ],
        )
    return len(mbids)
