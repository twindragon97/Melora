"""Lectura de las entradas del perfil de un usuario.

Una transacción de lectura con el rol del worker. Las sentencias que ya lee el evaluador de readiness
se importan de `melora.lastfm.readiness_store`; aquí sólo se añaden las de pistas y nombres.
Con `use_listening_history` apagado `listen` no se consulta en absoluto. Todas las consultas
filtran por `user_id`; sin registros.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.normalization import normalize_name
from melora.lastfm.readiness_store import (
    _SELECT_FOLLOWED,
    _SELECT_FOLLOWED_EXTERNAL,
    _SELECT_LIKES,
    _SELECT_LOCAL_LISTENS,
    _SELECT_LOVED,
    _SELECT_RECENT_ARTISTS,
    _SELECT_SETTING,
    _SELECT_TOP_ARTISTS,
)
from melora.personalization.profile import DEFAULT_SEED_COUNT, Profile, TrackKey, build_profile

_SELECT_TOP_TRACKS = text(
    "SELECT artist_key, title_key, max(COALESCE(playcount, 0)) AS playcount FROM personalization_signal "
    "WHERE user_id = :user_id AND kind = 'top_track' GROUP BY artist_key, title_key"
)
_SELECT_RECENT_TRACKS = text(
    "SELECT artist_key, title_key, count(*) AS plays FROM personalization_signal "
    "WHERE user_id = :user_id AND kind = 'recent_track' GROUP BY artist_key, title_key"
)
# Un solo salto a propósito, no un descuido: ver la nota sobre `_SELECT_LOCAL_LISTENS` en `readiness_store`
# (0071 comprime las cadenas; si hubiera cadenas largas, hay que revisar este sitio).
_SELECT_LISTEN_TRACKS = text(
    "SELECT artist.name_normalized AS artist_key, live.title_normalized AS title_key, count(*) AS listens "
    "FROM listen JOIN track ON track.id = listen.track_id "
    "JOIN track live ON live.id = COALESCE(track.merged_into_id, track.id) "
    "JOIN artist ON artist.id = live.primary_artist_id "
    "WHERE listen.user_id = :user_id GROUP BY artist.name_normalized, live.title_normalized"
)
# El worker sólo lee `id` y `name_normalized` de `artist`, así que el nombre de visualización sale de la
# señal de Last.fm; el resto de semillas usa su clave (`build_profile`).
_SELECT_ARTIST_NAMES = text(
    "SELECT DISTINCT ON (artist_key) artist_key, artist_name FROM personalization_signal "
    "WHERE user_id = :user_id ORDER BY artist_key, artist_name"
)
# Nombre de respaldo para las claves sin señal (cuentas sin Last.fm). Orden de preferencia: caché de Last.fm,
# caché de ListenBrainz, nombre con el que otros artistas listan a éste. La fila de ListenBrainz sólo vale si su
# nombre no es la propia clave: a veces se copió de una semilla ya normalizada. Entre los similares gana el nombre
# más repetido y, a igualdad, el menor, para que el resultado sea determinista.
_SELECT_GRAPH_ARTIST_NAMES = text(
    "SELECT DISTINCT ON (artist_key) artist_key, artist_name FROM ("
    "SELECT artist_key, artist_name, 2 AS preference, 0 AS repeats FROM graph_artist "
    "WHERE provider = 'lastfm' AND artist_key = ANY(:keys) "
    "UNION ALL "
    "SELECT artist_key, artist_name, 3, 0 FROM graph_artist "
    "WHERE provider = 'listenbrainz' AND artist_key = ANY(:keys) AND artist_name <> artist_key "
    "UNION ALL "
    "SELECT similar_key, similar_name, 4, count(*) FROM graph_similar_artist "
    "WHERE similar_key = ANY(:keys) AND similar_name <> similar_key GROUP BY similar_key, similar_name"
    ") names ORDER BY artist_key, preference, repeats DESC, artist_name"
)


@dataclass(frozen=True, slots=True)
class ArtistSignals:
    """Las fuentes por artista que alimentan a la vez el perfil y las exclusiones de Discovery."""

    overall: dict[str, int]
    month: dict[str, int]
    recent: dict[str, int]
    loved: list[TrackKey]
    likes: list[TrackKey]
    followed: set[str]
    local_listens: dict[str, int]  # vacío con `use_listening_history` apagado: `listen` no se consulta


async def read_use_listening_history(connection: AsyncConnection, user_id: UUID) -> bool:
    value = (await connection.execute(_SELECT_SETTING, {"user_id": user_id})).scalar_one_or_none()
    return True if value is None else value


async def read_artist_signals(
    connection: AsyncConnection, user_id: UUID, *, use_listening_history: bool
) -> ArtistSignals:
    params = {"user_id": user_id}
    overall: dict[str, int] = {}
    month: dict[str, int] = {}
    for row in (await connection.execute(_SELECT_TOP_ARTISTS, params)).mappings():
        target = month if row["period"] == "1month" else overall
        target[row["artist_key"]] = max(target.get(row["artist_key"], 0), row["playcount"])
    recent = {
        row["artist_key"]: row["playcount"]
        for row in (await connection.execute(_SELECT_RECENT_ARTISTS, params)).mappings()
    }
    loved = [(r["artist_key"], r["title_key"]) for r in (await connection.execute(_SELECT_LOVED, params)).mappings()]
    likes = [(r["artist_key"], r["title_key"]) for r in (await connection.execute(_SELECT_LIKES, params)).mappings()]
    followed = {row["artist_key"] for row in (await connection.execute(_SELECT_FOLLOWED, params)).mappings()}
    followed.update(
        normalize_name(row["name"])
        for row in (await connection.execute(_SELECT_FOLLOWED_EXTERNAL, params)).mappings()
    )
    local_listens: dict[str, int] = {}
    if use_listening_history:  # apagado: `listen` ni se lee
        local_listens = {
            r["artist_key"]: r["listens"]
            for r in (await connection.execute(_SELECT_LOCAL_LISTENS, params)).mappings()
        }
    return ArtistSignals(overall, month, recent, loved, likes, followed, local_listens)


class PostgresProfileStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def read_use_listening_history(self, user_id: UUID) -> bool:
        async with self._engine.connect() as connection:
            return await read_use_listening_history(connection, user_id)

    async def load_profile(self, user_id: UUID, *, seed_count: int = DEFAULT_SEED_COUNT) -> Profile:
        params = {"user_id": user_id}
        async with self._engine.connect() as connection:
            use_history = await read_use_listening_history(connection, user_id)
            signals = await read_artist_signals(connection, user_id, use_listening_history=use_history)
            top_tracks: dict[TrackKey, int] = {
                (r["artist_key"], r["title_key"]): r["playcount"]
                for r in (await connection.execute(_SELECT_TOP_TRACKS, params)).mappings()
            }
            recent_tracks: dict[TrackKey, int] = {
                (r["artist_key"], r["title_key"]): r["plays"]
                for r in (await connection.execute(_SELECT_RECENT_TRACKS, params)).mappings()
            }
            listen_tracks: dict[TrackKey, int] = {}
            if use_history:
                listen_tracks = {
                    (r["artist_key"], r["title_key"]): r["listens"]
                    for r in (await connection.execute(_SELECT_LISTEN_TRACKS, params)).mappings()
                }
            names = {
                row["artist_key"]: row["artist_name"]
                for row in (await connection.execute(_SELECT_ARTIST_NAMES, params)).mappings()
            }
            profile_keys = {
                *signals.overall,
                *signals.month,
                *signals.recent,
                *signals.local_listens,
                *signals.followed,
                *(key for key, _ in signals.loved),
                *(key for key, _ in signals.likes),
                *(key for key, _ in top_tracks),
                *(key for key, _ in recent_tracks),
                *(key for key, _ in listen_tracks),
            }
            missing_keys = sorted(profile_keys - names.keys())
            if missing_keys:
                for row in (await connection.execute(_SELECT_GRAPH_ARTIST_NAMES, {"keys": missing_keys})).mappings():
                    names[row["artist_key"]] = row["artist_name"]
        return build_profile(
            use_listening_history=use_history,
            artist_names=names,
            lastfm_overall=signals.overall,
            lastfm_month=signals.month,
            lastfm_recent_30d=signals.recent,
            local_listens=signals.local_listens,
            loved=signals.loved,
            likes=signals.likes,
            followed=signals.followed,
            top_track_playcounts=top_tracks,
            recent_track_plays=recent_tracks,
            listen_playcounts=listen_tracks,
            seed_count=seed_count,
        )
