"""Del nombre de un artista de Melora a su MBID, y la demanda sin usuario de filas de ListenBrainz.

El MBID sale de tres fuentes que valen lo mismo: lo ya guardado en `graph_artist.external_id` de ListenBrainz, los
vecinos de otros artistas (`graph_similar_artist.similar_external_id`) y el catálogo (`artist_provider_ref` de
MusicBrainz unido a `artist` por la clave normalizada). Si entre todas hay dos o más MBID distintos para la misma
clave hay homónimos: no se elige ninguno y, si la fila ya existía, se reinicia o se retira. Nunca se busca el MBID
por nombre en internet.

Las tablas son compartidas y no llevan usuario: nada de lo que se escribe aquí dice quién lo pidió.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.listenbrainz.graph_writer import SOURCE_TOP_RECORDINGS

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
# Una fila que el lector ya respondió no vuelve a quedar pendiente; sólo se rellena el MBID de una retirada.
_INSERT_PENDING_ARTIST = text(
    "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id) "
    "VALUES ('listenbrainz', :artist_key, :artist_name, :version, :external_id) "
    "ON CONFLICT (provider, artist_key) DO UPDATE SET external_id = EXCLUDED.external_id "
    "WHERE graph_artist.external_id IS NULL"
)
_LOCK_ROWS = text(
    "SELECT 1 FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = ANY(CAST(:keys AS text[])) "
    "ORDER BY artist_key FOR UPDATE"
)
# Primera sentencia sobre `graph_artist` de quien va a tocar varias claves a la vez (la demanda del pool y el
# evaluador): todas las filas de esas claves, de cualquier proveedor, en orden `(clave, proveedor)`.
_LOCK_KEYS = text(
    "SELECT 1 FROM graph_artist WHERE artist_key = ANY(CAST(:keys AS text[])) "
    "ORDER BY artist_key, provider FOR UPDATE"
)
# `IS DISTINCT FROM` en el propio UPDATE: si otra llamada ya dejó la fila con este MBID, no se reinicia otra vez
# (el lector pudo escribir sus hijas entre medias) y la clave no vuelve en `RETURNING`.
_RESET_ROW = text(
    "UPDATE graph_artist SET external_id = :external_id, "
    "similar_status = NULL, similar_next_due_at = NULL, similar_claimed_until = NULL, "
    "tags_status = NULL, tags_next_due_at = NULL, tags_claimed_until = NULL, "
    "top_tracks_status = NULL, top_tracks_next_due_at = NULL, top_tracks_claimed_until = NULL "
    "WHERE provider = 'listenbrainz' AND artist_key = :artist_key "
    "AND external_id IS DISTINCT FROM :external_id RETURNING artist_key"
)
# De las duraciones sólo se van las que vinieron de las mejores grabaciones del MBID anterior. Las del lector de
# etiquetas (`recording_metadata` y `musicbrainz_recording`) salen del nombre del artista de la grabación, no de este
# MBID, y volver a pedirlas gasta cupo de MusicBrainz.
_DELETE_CHILDREN = (
    *(
        text(f"DELETE FROM {table} WHERE provider = 'listenbrainz' AND artist_key = ANY(CAST(:keys AS text[]))")
        for table in ("graph_similar_artist", "graph_artist_tag", "graph_artist_top_track")
    ),
    text(
        f"DELETE FROM graph_track_duration WHERE provider = 'listenbrainz' AND source = '{SOURCE_TOP_RECORDINGS}' "
        "AND artist_key = ANY(CAST(:keys AS text[]))"
    ),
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
    """Un solo MBID distinto entre el guardado, los de vecinos y los de catálogo; con dos o más, `None`.

    El guardado es copia de una resolución anterior, no una confirmación: si luego el catálogo aprende otro MBID
    para la misma clave, hay homónimos y la fuente antigua no debe seguir sirviendo el grafo de otro artista.
    """
    distinct = {mbid for mbid in map(_normalized_mbid, [learned, *neighbours, *catalog]) if mbid is not None}
    if len(distinct) != 1:
        return None
    return next(iter(distinct))


async def _resolve(
    connection: AsyncConnection, keys: list[str]
) -> tuple[dict[str, str], dict[str, str]]:
    """`(resueltos, guardados)`: el MBID elegido por clave y el que ya había en `graph_artist`."""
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
    return {key: mbid for key, mbid in resolved.items() if mbid is not None}, learned


async def resolve_mbids(connection: AsyncConnection, artist_keys: Collection[str]) -> dict[str, str]:
    """`artist_key -> MBID` de las claves que tienen uno sin ambigüedad, en tres consultas para todo el lote."""
    keys = sorted(set(artist_keys))
    if not keys:
        return {}
    return (await _resolve(connection, keys))[0]


async def _reset_changed_rows(
    connection: AsyncConnection, mbids: Mapping[str, str], stored: Mapping[str, str]
) -> None:
    """Las filas cuyo MBID cambió (o quedó sin resolver) pierden lo leído y quedan pendientes de nuevo.

    Sin MBID la fila se conserva con `external_id` nulo, que el lector no reclama; el siguiente paso, con el
    conflicto resuelto, la rellena (retirar y rellenar son dos pasos, no un cambio directo de A a B). La decisión
    se vuelve a comprobar en el UPDATE y sólo se borran las hijas de las claves que de verdad se reiniciaron.
    Bloqueo previo en orden de clave, como el escritor de ListenBrainz, para no interbloquearse con él.
    """
    changed = sorted(key for key, old in stored.items() if mbids.get(key) != _normalized_mbid(old))
    if not changed:
        return
    await connection.execute(_LOCK_ROWS, {"keys": changed})
    reset: list[str] = []
    for key in changed:
        returned = await connection.execute(_RESET_ROW, {"artist_key": key, "external_id": mbids.get(key)})
        reset.extend(row[0] for row in returned)
    if not reset:
        return
    for delete in _DELETE_CHILDREN:
        await connection.execute(delete, {"keys": reset})


async def lock_artist_keys(connection: AsyncConnection, artist_keys: Collection[str]) -> None:
    """Bloquea las filas existentes de `graph_artist` de esas claves, en orden `(clave, proveedor)`.

    Quien toque varias claves en una misma transacción lo llama antes de cualquier otra sentencia sobre la tabla:
    dos transacciones que cruzan claves toman así los bloqueos en el mismo orden.
    Cubre las filas que ya existen. Las que nacen entre medias (`request_artist_rows` las inserta en orden de
    clave) no estaban bloqueadas y, con tres transacciones, pueden dar un interbloqueo que Postgres detecta
    (`40P01`); quien llama lo reintenta en su siguiente pasada.
    """
    keys = sorted(set(artist_keys))
    if keys:
        await connection.execute(_LOCK_KEYS, {"keys": keys})


async def request_artist_rows(connection: AsyncConnection, names_by_key: Mapping[str, str]) -> int:
    """Deja pendientes (estados `NULL`) las filas de ListenBrainz de los artistas con MBID.

    Una fila ya leída con el mismo MBID no se toca. Si la resolución cambió respecto al MBID guardado, la fila se
    reinicia o se retira (`_reset_changed_rows`). Devuelve cuántas claves tenían MBID, no cuántas filas se crearon.
    """
    keys = sorted(set(names_by_key))
    if not keys:
        return 0
    mbids, stored = await _resolve(connection, keys)
    await _reset_changed_rows(connection, mbids, stored)
    if mbids:
        # `mbids` conserva el orden de `keys` (ordenadas): dos inserciones concurrentes toman los bloqueos en el
        # mismo orden y no se cruzan.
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
