"""SQL del grafo compartido por artista.

`lastfm_artist_cache`, `lastfm_similar_artist` y `lastfm_artist_tag` no llevan usuario: ninguna fila dice
quién las pidió. El usuario sólo interviene en dos sitios, y fuera de las tablas compartidas: las semillas se
leen de `personalization_signal` por `user_id`, y toda escritura abre su transacción tomando `lastfm_link FOR
SHARE` con la clave con la que se leyó (misma defensa que `signal_store.py`). Si el vínculo cambió, se descarta.
Sin registros: no hay nada aquí que deba salir a un log.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.artist_graph import (
    FULL_SEED_COUNT,
    INITIAL_SEED_COUNT,
    SIMILAR,
    TAGS,
    TOP_TRACKS,
    CachedArtist,
    GraphSeed,
    GraphWork,
    replaces_rows,
)
from melora.lastfm.signal_store import LinkGuard
from melora.providers.lastfm_signal_parsers import ArtistTopTrackRow, SimilarArtistRow, TagRow


def _seeds_sql(user_ref: str) -> str:
    """Las semillas de un usuario: sus artistas top por `playcount` máximo; 10 en `insufficient`, 25 después.

    `user_ref` es `:user_id` o `link.user_id` (para el reclamo del turno). El peso completo es del
    evaluador; aquí basta el orden de los top.
    """
    return (
        "SELECT ranked.artist_key, ranked.artist_name, ranked.position FROM ("
        "SELECT per_artist.artist_key, per_artist.artist_name, "
        "row_number() OVER (ORDER BY per_artist.playcount DESC, per_artist.artist_key) AS position FROM ("
        "SELECT DISTINCT ON (artist_key) artist_key, artist_name, COALESCE(playcount, 0) AS playcount "
        f"FROM personalization_signal WHERE user_id = {user_ref} AND kind = 'top_artist' "
        "ORDER BY artist_key, COALESCE(playcount, 0) DESC) per_artist) ranked "
        "WHERE ranked.position <= CASE WHEN COALESCE((SELECT engine_state FROM personalization_readiness "
        f"WHERE user_id = {user_ref}), 'insufficient') = 'insufficient' "
        f"THEN {INITIAL_SEED_COUNT} ELSE {FULL_SEED_COUNT} END"
    )


#: Para el reclamo del turno: el usuario tiene una semilla sin pedir o vencida. Debe coincidir exactamente con
#: `pick_graph_work`, o el turno se reclamaría sin trabajo que hacer.
GRAPH_WORK_PENDING_SQL = (
    f"EXISTS (SELECT 1 FROM ({_seeds_sql('link.user_id')}) seed "
    "LEFT JOIN lastfm_artist_cache graph_cache ON graph_cache.artist_key = seed.artist_key "
    "WHERE graph_cache.artist_key IS NULL "
    "OR graph_cache.similar_next_due_at IS NULL OR graph_cache.similar_next_due_at <= :now "
    "OR graph_cache.tags_next_due_at IS NULL OR graph_cache.tags_next_due_at <= :now "
    "OR graph_cache.top_tracks_next_due_at IS NULL OR graph_cache.top_tracks_next_due_at <= :now)"
)

_SELECT_SEEDS = text(f"SELECT artist_key, artist_name FROM ({_seeds_sql(':user_id')}) seed ORDER BY position")
_SELECT_CACHED = text(
    "SELECT artist_key, similar_next_due_at, tags_next_due_at, artist_name, similar_status, tags_status, "
    "top_tracks_next_due_at, top_tracks_status "
    "FROM lastfm_artist_cache "
    "WHERE artist_key = ANY(:keys)"
)
_LOCK_LINK = text(
    "SELECT 1 FROM lastfm_link WHERE user_id = :user_id AND status = 'linked' "
    "AND lastfm_username_key = :username_key FOR SHARE"
)
# Una lectura sin filas no consolida el nombre. Con una lectura `ok` previa (de cualquiera de las tres
# dimensiones) se conserva el guardado; sin ella manda el de la semilla actual. Una lectura `ok` lo fija siempre.
_NAME_ON_CONFLICT = (
    "CASE WHEN EXCLUDED.{kind}_status = 'ok' THEN EXCLUDED.artist_name "
    "WHEN lastfm_artist_cache.similar_status = 'ok' OR lastfm_artist_cache.tags_status = 'ok' "
    "OR lastfm_artist_cache.top_tracks_status = 'ok' "
    "THEN lastfm_artist_cache.artist_name ELSE EXCLUDED.artist_name END"
)
# `last_used_at` no se toca al actualizar: lo fija el evaluador y alimenta la purga LRU.
_UPSERT_CACHE = {
    SIMILAR: text(
        "INSERT INTO lastfm_artist_cache (provider, artist_key, artist_name, normalizer_version, similar_status, "
        "similar_next_due_at) VALUES ('lastfm', :artist_key, :artist_name, :version, :status, :next_due_at) "
        "ON CONFLICT (provider, artist_key) DO UPDATE SET artist_name = "
        + _NAME_ON_CONFLICT.format(kind="similar") + ", "
        "normalizer_version = EXCLUDED.normalizer_version, similar_status = EXCLUDED.similar_status, "
        "similar_next_due_at = EXCLUDED.similar_next_due_at"
    ),
    TAGS: text(
        "INSERT INTO lastfm_artist_cache (provider, artist_key, artist_name, normalizer_version, tags_status, "
        "tags_next_due_at) VALUES ('lastfm', :artist_key, :artist_name, :version, :status, :next_due_at) "
        "ON CONFLICT (provider, artist_key) DO UPDATE SET artist_name = "
        + _NAME_ON_CONFLICT.format(kind="tags") + ", "
        "normalizer_version = EXCLUDED.normalizer_version, tags_status = EXCLUDED.tags_status, "
        "tags_next_due_at = EXCLUDED.tags_next_due_at"
    ),
    TOP_TRACKS: text(
        "INSERT INTO lastfm_artist_cache (provider, artist_key, artist_name, normalizer_version, top_tracks_status, "
        "top_tracks_next_due_at) VALUES ('lastfm', :artist_key, :artist_name, :version, :status, :next_due_at) "
        "ON CONFLICT (provider, artist_key) DO UPDATE SET artist_name = "
        + _NAME_ON_CONFLICT.format(kind="top_tracks") + ", "
        "normalizer_version = EXCLUDED.normalizer_version, top_tracks_status = EXCLUDED.top_tracks_status, "
        "top_tracks_next_due_at = EXCLUDED.top_tracks_next_due_at"
    ),
}
_SELECT_PREVIOUS_STATUS = {
    SIMILAR: text(
        "SELECT similar_status FROM lastfm_artist_cache WHERE provider = 'lastfm' AND artist_key = :artist_key "
        "FOR UPDATE"
    ),
    TAGS: text(
        "SELECT tags_status FROM lastfm_artist_cache WHERE provider = 'lastfm' AND artist_key = :artist_key "
        "FOR UPDATE"
    ),
    TOP_TRACKS: text(
        "SELECT top_tracks_status FROM lastfm_artist_cache WHERE provider = 'lastfm' AND artist_key = :artist_key "
        "FOR UPDATE"
    ),
}
_DELETE_SIMILAR = text("DELETE FROM lastfm_similar_artist WHERE provider = 'lastfm' AND artist_key = :artist_key")
_INSERT_SIMILAR = text(
    "INSERT INTO lastfm_similar_artist (provider, artist_key, similar_key, similar_name, match) "
    "VALUES ('lastfm', :artist_key, :similar_key, :similar_name, :match)"
)
_DELETE_TAGS = text("DELETE FROM lastfm_artist_tag WHERE provider = 'lastfm' AND artist_key = :artist_key")
_INSERT_TAG = text(
    "INSERT INTO lastfm_artist_tag (provider, artist_key, tag_key, tag_name, weight) "
    "VALUES ('lastfm', :artist_key, :tag_key, :tag_name, :weight)"
)
_DELETE_TOP_TRACKS = text(
    "DELETE FROM lastfm_artist_top_track WHERE provider = 'lastfm' AND artist_key = :artist_key"
)
_INSERT_TOP_TRACK = text(
    "INSERT INTO lastfm_artist_top_track (provider, artist_key, title_key, title, rank) "
    "VALUES ('lastfm', :artist_key, :title_key, :title, :rank)"
)


class PostgresArtistGraphStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def seeds(self, user_id: UUID) -> list[GraphSeed]:
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_SELECT_SEEDS, {"user_id": user_id})).mappings().all()
        return [GraphSeed(row["artist_key"], row["artist_name"]) for row in rows]

    async def cached(self, artist_keys: Sequence[str]) -> dict[str, CachedArtist]:
        if not artist_keys:
            return {}
        async with self._engine.connect() as connection:
            rows = (await connection.execute(_SELECT_CACHED, {"keys": list(artist_keys)})).mappings().all()
        return {
            row["artist_key"]: CachedArtist(
                row["similar_next_due_at"],
                row["tags_next_due_at"],
                row["artist_name"],
                row["similar_status"],
                row["tags_status"],
                row["top_tracks_next_due_at"],
                row["top_tracks_status"],
            )
            for row in rows
        }

    async def record(
        self,
        guard: LinkGuard,
        work: GraphWork,
        status: str,
        rows: Sequence[SimilarArtistRow] | Sequence[TagRow] | Sequence[ArtistTopTrackRow],
        *,
        queried_name: str | None,
        next_due_at: datetime,
        retry_due_at: datetime,
    ) -> bool:
        """Guarda el resultado de un artista en una transacción. `False`: el vínculo cambió y se descartó.

        Un `empty`/`unknown` sobre filas con estado previo `ok` las conserva y sólo mueve estado y plazo
        (`replaces_rows`); el plazo es entonces `retry_due_at` (24 h) y no `next_due_at`. Con el estado previo
        ya `empty`/`unknown` las borra. El estado previo se lee con la fila
        bloqueada (`FOR UPDATE`) en esta misma transacción; sin fila de caché no hay nada que conservar.
        El nombre corregido de Last.fm sustituye al del perfil; la clave sigue siendo la de la semilla.
        """
        seed = work.seed
        async with self._engine.begin() as connection:
            locked = await connection.execute(
                _LOCK_LINK, {"user_id": guard.user_id, "username_key": guard.username_key}
            )
            if locked.first() is None:
                return False
            previous_status = (
                await connection.execute(_SELECT_PREVIOUS_STATUS[work.kind], {"artist_key": seed.artist_key})
            ).scalar_one_or_none()
            replaces = replaces_rows(status, previous_status)
            await connection.execute(
                _UPSERT_CACHE[work.kind],
                {
                    "artist_key": seed.artist_key,
                    "artist_name": queried_name or seed.artist_name,
                    "version": NORMALIZER_VERSION,
                    "status": status,
                    "next_due_at": next_due_at if replaces else retry_due_at,
                },
            )
            if not replaces:
                return True
            if work.kind == SIMILAR:
                await connection.execute(_DELETE_SIMILAR, {"artist_key": seed.artist_key})
                similar = _distinct_similar(seed.artist_key, rows)  # type: ignore[arg-type]
                if similar:
                    await connection.execute(_INSERT_SIMILAR, similar)
            elif work.kind == TAGS:
                await connection.execute(_DELETE_TAGS, {"artist_key": seed.artist_key})
                tags = _distinct_tags(seed.artist_key, rows)  # type: ignore[arg-type]
                if tags:
                    await connection.execute(_INSERT_TAG, tags)
            elif work.kind == TOP_TRACKS:
                await connection.execute(_DELETE_TOP_TRACKS, {"artist_key": seed.artist_key})
                top_tracks = _distinct_top_tracks(seed.artist_key, rows)  # type: ignore[arg-type]
                if top_tracks:
                    await connection.execute(_INSERT_TOP_TRACK, top_tracks)
            else:
                raise ValueError(f"tipo de trabajo de grafo desconocido: {work.kind!r}")
        return True


def _distinct_similar(artist_key: str, rows: Sequence[SimilarArtistRow]) -> list[dict[str, object]]:
    """Dos nombres pueden normalizar a la misma clave: la clave primaria exige uno, el de mayor `match`."""
    best: dict[str, SimilarArtistRow] = {}
    for row in rows:
        if row.similar_key not in best or row.match > best[row.similar_key].match:
            best[row.similar_key] = row
    return [
        {"artist_key": artist_key, "similar_key": key, "similar_name": row.similar_name, "match": row.match}
        for key, row in best.items()
    ]


def _distinct_tags(artist_key: str, rows: Sequence[TagRow]) -> list[dict[str, object]]:
    best: dict[str, TagRow] = {}
    for row in rows:
        if row.tag_key not in best or row.weight > best[row.tag_key].weight:
            best[row.tag_key] = row
    return [
        {"artist_key": artist_key, "tag_key": key, "tag_name": row.tag_name, "weight": row.weight}
        for key, row in best.items()
    ]


def _distinct_top_tracks(artist_key: str, rows: Sequence[ArtistTopTrackRow]) -> list[dict[str, object]]:
    """Dos títulos pueden normalizar a la misma clave: se queda el de menor `rank` (el mejor puesto)."""
    best: dict[str, ArtistTopTrackRow] = {}
    for row in rows:
        if row.title_key not in best or row.rank < best[row.title_key].rank:
            best[row.title_key] = row
    return [
        {"artist_key": artist_key, "title_key": key, "title": row.title, "rank": row.rank}
        for key, row in best.items()
    ]
