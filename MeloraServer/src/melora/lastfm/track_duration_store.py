"""Caché compartida de duraciones de Last.fm: `lastfm_track_duration`.

Sin usuario: la duración de una pista no es dato privado. `duration_s` NULL quiere decir «Last.fm no la tiene»
(TTL corto); «sin consultar» es no tener fila, y un error transitorio no deja fila. Sin registros: nada de aquí
sale a un log.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION

SOURCE_TRACK_GET_INFO = "track_get_info"
SOURCE_TAG_TOP_TRACKS = "tag_top_tracks"

DURATION_TTL_WITH_VALUE = timedelta(days=30)
DURATION_TTL_UNKNOWN = timedelta(days=7)

# `track.getInfo` puede reescribir hasta una fila vigente: es la consulta dirigida y manda sobre la de la etiqueta.
_UPSERT_TRACK_INFO = text(
    "INSERT INTO lastfm_track_duration "
    "(provider, artist_key, title_key, normalizer_version, duration_s, source, checked_at, expires_at) "
    "VALUES ('lastfm', :artist_key, :title_key, :version, :duration_s, :source, now(), "
    "now() + make_interval(secs => CAST(:ttl_seconds AS double precision))) "
    "ON CONFLICT (provider, artist_key, title_key) DO UPDATE SET "
    "normalizer_version = EXCLUDED.normalizer_version, duration_s = EXCLUDED.duration_s, "
    "source = EXCLUDED.source, checked_at = EXCLUDED.checked_at, expires_at = EXCLUDED.expires_at"
)

# La lista de una etiqueta nunca pisa una fila vigente; una vencida (o de otra versión del normalizador)
# sí se sustituye, para que no quede una duración muerta que sólo `track.getInfo` podría renovar.
_INSERT_TAG_TOP_TRACK = text(
    "INSERT INTO lastfm_track_duration "
    "(provider, artist_key, title_key, normalizer_version, duration_s, source, checked_at, expires_at) "
    "VALUES ('lastfm', :artist_key, :title_key, :version, :duration_s, :source, now(), "
    "now() + make_interval(secs => CAST(:ttl_seconds AS double precision))) "
    "ON CONFLICT (provider, artist_key, title_key) DO UPDATE SET "
    "normalizer_version = EXCLUDED.normalizer_version, duration_s = EXCLUDED.duration_s, "
    "source = EXCLUDED.source, checked_at = EXCLUDED.checked_at, expires_at = EXCLUDED.expires_at "
    "WHERE lastfm_track_duration.expires_at <= now() "
    "OR lastfm_track_duration.normalizer_version <> EXCLUDED.normalizer_version"
)


class PostgresTrackDurationStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def record_from_track_info(self, key: tuple[str, str], duration_s: int | None) -> None:
        """Resultado de `track.getInfo`; `None` es «Last.fm no la tiene». Reescribe una fila anterior."""
        ttl = DURATION_TTL_UNKNOWN if duration_s is None else DURATION_TTL_WITH_VALUE
        async with self._engine.begin() as connection:
            await connection.execute(
                _UPSERT_TRACK_INFO,
                {
                    "artist_key": key[0],
                    "title_key": key[1],
                    "version": NORMALIZER_VERSION,
                    "duration_s": duration_s,
                    "source": SOURCE_TRACK_GET_INFO,
                    "ttl_seconds": ttl.total_seconds(),
                },
            )

    async def record_from_tag_top_tracks(self, rows: Sequence[tuple[tuple[str, str], int | None]]) -> None:
        """Duraciones que trae `tag.getTopTracks`. Sólo las de valor positivo, y sin pisar ninguna fila vigente."""
        async with self._engine.begin() as connection:
            await insert_tag_durations(connection, rows)


async def insert_tag_durations(connection: AsyncConnection, rows: Sequence[tuple[tuple[str, str], int | None]]) -> None:
    """Guarda las duraciones de una etiqueta en la transacción de quien llama.

    `tag_cache_store` la usa junto a las filas de la etiqueta.
    """
    # Una clave repetida en el lote haría fallar `DO UPDATE` ("a second time"); manda la primera, la mejor ordenada.
    first_by_key = {key: duration_s for key, duration_s in reversed(rows) if duration_s is not None and duration_s > 0}
    params = [
        {
            "artist_key": key[0],
            "title_key": key[1],
            "version": NORMALIZER_VERSION,
            "duration_s": duration_s,
            "source": SOURCE_TAG_TOP_TRACKS,
            "ttl_seconds": DURATION_TTL_WITH_VALUE.total_seconds(),
        }
        for key, duration_s in first_by_key.items()
    ]
    if params:
        await connection.execute(_INSERT_TAG_TOP_TRACK, params)
