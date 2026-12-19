"""Caché compartida de `tag.getTopTracks`: `graph_tag` y `graph_tag_track`.

Sin usuario y sin guarda de vínculo: la lista de una etiqueta no es dato privado y no la dispara un dato privado
(el nombre de la etiqueta sale de `graph_artist_tag`, que ya es compartida). Sin registros: nada de aquí sale a
un log.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.artist_graph import replaces_rows
from melora.lastfm.track_duration_store import insert_tag_durations
from melora.personalization.graph_rows import fold_artist_tags, fold_tag_tracks
from melora.personalization.graph_freshness import GRACE_PARAMS, TAG_DUE, TAGS_DUE, child_row_fresh
from melora.personalization.graph_provider_access import GRAPH_PROVIDERS
from melora.personalization.profile import TrackKey
from melora.personalization.tag_fill import ArtistTag, TagTrack
from melora.personalization.wanted_tags import TagCacheState
from melora.providers.lastfm_signal_parsers import TagTopTrackRow

_SELECT_ARTIST_TAGS = text(
    "SELECT c.provider, c.artist_key, c.tag_key, c.tag_name, c.weight FROM graph_artist_tag c "
    "WHERE c.artist_key = ANY(:keys) AND c.provider = ANY(CAST(:readable AS text[])) "
    f"AND {child_row_fresh('c', TAGS_DUE)} "
    "ORDER BY c.artist_key, array_position(CAST(:order AS text[]), c.provider), c.weight DESC, c.tag_key"
)
_SELECT_TAG_TOP_TRACKS = text(
    "SELECT c.provider, c.tag_key, c.artist_key, c.title_key, c.artist_name, c.title, c.rank FROM graph_tag_track c "
    "WHERE c.tag_key = ANY(:keys) AND c.provider = ANY(CAST(:readable AS text[])) "
    f"AND {child_row_fresh('c', TAG_DUE, parent_table='graph_tag', key='tag_key')} "
    "ORDER BY c.tag_key, c.rank"
)
_SELECT_CACHE_STATE = text(
    "SELECT tag_key, normalizer_version, next_due_at FROM graph_tag "
    "WHERE provider = 'lastfm' AND tag_key = ANY(:keys) AND next_due_at IS NOT NULL"
)
_SELECT_PREVIOUS_STATUS = text(
    "SELECT status FROM graph_tag WHERE provider = 'lastfm' AND tag_key = :tag_key FOR UPDATE"
)
_UPSERT_CACHE = text(
    "INSERT INTO graph_tag (provider, tag_key, tag_name, normalizer_version, status, next_due_at) "
    "VALUES ('lastfm', :tag_key, :tag_name, :version, :status, :next_due_at) "
    "ON CONFLICT (provider, tag_key) DO UPDATE SET tag_name = EXCLUDED.tag_name, "
    "normalizer_version = EXCLUDED.normalizer_version, status = EXCLUDED.status, "
    "next_due_at = EXCLUDED.next_due_at"
)
_DELETE_ROWS = text("DELETE FROM graph_tag_track WHERE provider = 'lastfm' AND tag_key = :tag_key")
_INSERT_ROW = text(
    "INSERT INTO graph_tag_track (provider, tag_key, artist_key, title_key, artist_name, title, rank) "
    "VALUES ('lastfm', :tag_key, :artist_key, :title_key, :artist_name, :title, :rank) "
    "ON CONFLICT (provider, tag_key, artist_key, title_key) DO NOTHING"
)


class PostgresTagCacheStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def artist_tags(
        self, artist_keys: Sequence[str], *, readable: Sequence[str]
    ) -> dict[str, tuple[ArtistTag, ...]]:
        """Etiquetas de los proveedores legibles de cada artista, por proveedor en orden fijo y de mayor a menor peso."""
        if not readable:
            return {}
        async with self._engine.connect() as connection:
            result = await connection.execute(
                _SELECT_ARTIST_TAGS,
                {"keys": list(artist_keys), "readable": list(readable), "order": list(GRAPH_PROVIDERS), **GRACE_PARAMS},
            )
            return fold_artist_tags(result.mappings().all())

    async def tag_top_tracks(
        self, tag_keys: Sequence[str], *, readable: Sequence[str]
    ) -> tuple[dict[str, tuple[TagTrack, ...]], dict[TrackKey, tuple[str, str]]]:
        """Las pistas guardadas de cada etiqueta (proveedores legibles combinados por rango) y sus nombres `(artista, título)`."""
        if not readable:
            return {}, {}
        async with self._engine.connect() as connection:
            result = await connection.execute(
                _SELECT_TAG_TOP_TRACKS, {"keys": list(tag_keys), "readable": list(readable), **GRACE_PARAMS}
            )
            return fold_tag_tracks(result.mappings().all())

    async def cache_state(self, tag_keys: Sequence[str]) -> dict[str, TagCacheState]:
        async with self._engine.connect() as connection:
            result = await connection.execute(_SELECT_CACHE_STATE, {"keys": list(tag_keys)})
            return {row.tag_key: TagCacheState(row.normalizer_version, row.next_due_at) for row in result}

    async def record(
        self,
        tag_key: str,
        tag_name: str,
        status: str,
        rows: Sequence[TagTopTrackRow],
        *,
        next_due_at: datetime,
    ) -> None:
        """Una lectura de la etiqueta, en una transacción. Un vacío sobre `ok` conserva las filas (como el grafo).

        Las duraciones de las filas leídas se escriben aunque la lista previa se conserve:
        son datos válidos.
        """
        async with self._engine.begin() as connection:
            previous = (await connection.execute(_SELECT_PREVIOUS_STATUS, {"tag_key": tag_key})).scalar_one_or_none()
            await connection.execute(
                _UPSERT_CACHE,
                {
                    "tag_key": tag_key,
                    "tag_name": tag_name,
                    "version": NORMALIZER_VERSION,
                    "status": status,
                    "next_due_at": next_due_at,
                },
            )
            if replaces_rows(status, previous):
                await connection.execute(_DELETE_ROWS, {"tag_key": tag_key})
                if rows:
                    await connection.execute(
                        _INSERT_ROW,
                        [
                            {
                                "tag_key": tag_key,
                                "artist_key": row.artist_key,
                                "title_key": row.title_key,
                                "artist_name": row.artist_name,
                                "title": row.title,
                                "rank": row.rank,
                            }
                            for row in rows
                        ],
                    )
            await insert_tag_durations(
                connection, [((row.artist_key, row.title_key), row.duration_s) for row in rows]
            )



