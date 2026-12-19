"""Lectura de lo que `plan_batch` y la cola de candidatos necesitan, salvo el perfil.

Una sola conexión de lectura con el rol del worker; el perfil llega ya cargado (`PostgresProfileStore`). El
orden importa: primero los similares de las semillas, con ellos las exclusiones y el pool de Discovery, y sólo
entonces las mejores pistas de las semillas y del pool. Las exclusiones reutilizan las lecturas de
`profile_store` (`read_artist_signals`), sin SQL duplicado. Todas las consultas de usuario filtran por
`user_id`; las cachés del grafo (Last.fm, ListenBrainz) son compartidas y se piden por clave de artista.

Generaciones («las 2 generaciones anteriores» a la que se va a construir):
- `published_tracks[ref]`: pistas de `current_generation` del mix.
- `recent_tracks[ref]`: pistas de `current_generation` y `current_generation - 1`. La nueva tanda se construye
  aparte, así que las dos últimas ya publicadas son esas.
- `recent_artists`: artistas de `recent_tracks` del mix Discovery.

`progress` sólo tiene entradas de mixes que existen; el resto cae en «nunca publicado» (`candidate_queue`).
`filled` es el número de `mix_item` de la generación vigente si el mix está en llenado inicial
(`is_filling`); en una regeneración la tanda nueva es aparte y vale 0.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.personalization.batch_plan import DISCOVERY, MixRef, seeded_ref
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.discovery import discovery_excluded_artists, discovery_pool
from melora.personalization.genre_mix import select_genre_tags
from melora.lastfm.gate_store import read_gate_state
from melora.personalization.graph_freshness import (
    GRACE_PARAMS,
    SIMILAR_DUE,
    TAG_DUE,
    TAGS_DUE,
    TOP_TRACKS_DUE,
    child_row_fresh,
    own_row_fresh,
)
from melora.personalization.graph_provider_access import (
    ARTIST_TAGS,
    ARTIST_TOP_TRACKS,
    GRAPH_CAPABILITIES,
    GRAPH_PROVIDERS,
    SIMILAR_ARTISTS,
    TAG_TRACKS,
    graph_inputs,
    graph_provider_access,
)
from melora.personalization.graph_rows import (
    contributing_of,
    fold_artist_tags,
    fold_similar,
    fold_tag_tracks,
    fold_top_tracks,
    known_radio_graph,
)
from melora.personalization.mix_models import RadioEntryKind
from melora.personalization.profile import Profile, Seed, TrackKey
from melora.personalization.profile_store import read_artist_signals
from melora.personalization.radio_mix import radio_seed_state, recent_artist_plays
from melora.personalization.radio_on_demand import (
    OnDemandRadio,
    choose_album_entry_track,
    radio_regeneration_requested,
)
from melora.personalization.scoring import ProviderSimilar
from melora.personalization.tag_fill import ArtistTag, TagTrack
from melora.personalization.turn_queue import MixProgress

#: Ventana de «escuchas recientes» de la radio sugerida.
RADIO_RECENT_WINDOW = timedelta(days=7)
# Un solo salto a propósito: ver la nota sobre `_SELECT_LOCAL_LISTENS` en `readiness_store` (las escuchas de la
# absorbida cuentan bajo el artista de la superviviente; 0071 comprime las cadenas, revisar si hubiera largas).
_SELECT_LISTENS_SINCE = text(
    "SELECT artist.name_normalized AS artist_key, count(*) AS listens FROM listen "
    "JOIN track ON track.id = listen.track_id "
    "JOIN track live ON live.id = COALESCE(track.merged_into_id, track.id) "
    "JOIN artist ON artist.id = live.primary_artist_id "
    "WHERE listen.user_id = :user_id AND listen.started_at >= :since GROUP BY artist.name_normalized"
)
_SELECT_SIMILAR = text(
    "SELECT c.provider, c.artist_key, c.similar_key, c.match FROM graph_similar_artist c "
    "WHERE c.artist_key = ANY(CAST(:keys AS text[])) AND c.provider = ANY(CAST(:readable AS text[])) "
    f"AND {child_row_fresh('c', SIMILAR_DUE)}"
)
# El nombre con el que el proveedor listó al artista del pool: gana el primero en el orden fijo de proveedores
# (no el de mayor `match`, que no es comparable entre proveedores) y, dentro de él, el de mayor `match`.
_SELECT_POOL_NAMES = text(
    "SELECT DISTINCT ON (c.similar_key) c.similar_key, c.similar_name FROM graph_similar_artist c "
    "WHERE c.similar_key = ANY(CAST(:keys AS text[])) AND c.provider = ANY(CAST(:readable AS text[])) "
    f"AND {child_row_fresh('c', SIMILAR_DUE)} "
    "ORDER BY c.similar_key, array_position(CAST(:order AS text[]), c.provider), c.match DESC, c.artist_key"
)
# Una fila por artista: si algún proveedor legible ya respondió sobre similares y sobre pistas. Una fila de
# ListenBrainz caducada no cuenta como respuesta.
_SELECT_RADIO_GRAPH_KNOWN = text(
    "SELECT k.artist_key, "
    "COALESCE(bool_or(g.provider = ANY(CAST(:similar_readable AS text[])) AND g.similar_status IS NOT NULL "
    f"AND {own_row_fresh('g', SIMILAR_DUE)}), false) AS similar_known, "
    "COALESCE(bool_or(g.provider = ANY(CAST(:top_tracks_readable AS text[])) AND g.top_tracks_status IS NOT NULL "
    f"AND {own_row_fresh('g', TOP_TRACKS_DUE)}), false) AS top_tracks_known "
    "FROM unnest(CAST(:keys AS text[])) AS k(artist_key) "
    "LEFT JOIN graph_artist g ON g.artist_key = k.artist_key GROUP BY k.artist_key"
)
# Para decidir si un mix sembrado dejó de ser candidato basta el grafo de similares; las pistas no entran en la selección.
_SELECT_SIMILAR_KNOWN = text(
    "SELECT DISTINCT g.artist_key FROM graph_artist g WHERE g.artist_key = ANY(CAST(:keys AS text[])) "
    "AND g.similar_status IS NOT NULL AND g.provider = ANY(CAST(:readable AS text[])) "
    f"AND {own_row_fresh('g', SIMILAR_DUE)}"
)
_SELECT_TOP_TRACKS = text(
    "SELECT c.provider, c.artist_key, c.title_key, c.title, c.rank FROM graph_artist_top_track c "
    "WHERE c.artist_key = ANY(CAST(:keys AS text[])) AND c.provider = ANY(CAST(:readable AS text[])) "
    f"AND {child_row_fresh('c', TOP_TRACKS_DUE)} "
    "ORDER BY c.artist_key, c.rank, c.title_key"
)
_SELECT_ARTIST_NAMES = text(
    "SELECT DISTINCT ON (g.artist_key) g.artist_key, g.artist_name FROM graph_artist g "
    "WHERE g.artist_key = ANY(CAST(:keys AS text[])) AND g.provider = ANY(CAST(:readable AS text[])) "
    f"AND {own_row_fresh('g', TOP_TRACKS_DUE)} "
    "ORDER BY g.artist_key, array_position(CAST(:order AS text[]), g.provider)"
)
_SELECT_SIGNAL_NAMES = text(
    "SELECT DISTINCT ON (artist_key, title_key) artist_key, title_key, artist_name, title "
    "FROM personalization_signal WHERE user_id = :user_id "
    "AND kind IN ('top_track', 'loved', 'recent_track') AND title IS NOT NULL "
    "ORDER BY artist_key, title_key, kind, period"
)
_SELECT_ARTIST_TAGS = text(
    "SELECT c.provider, c.artist_key, c.tag_key, c.tag_name, c.weight FROM graph_artist_tag c "
    "WHERE c.artist_key = ANY(CAST(:keys AS text[])) AND c.provider = ANY(CAST(:readable AS text[])) "
    f"AND {child_row_fresh('c', TAGS_DUE)} "
    "ORDER BY c.artist_key, array_position(CAST(:order AS text[]), c.provider), c.weight DESC, c.tag_key"
)
_SELECT_TAG_TRACKS = text(
    "SELECT c.provider, c.tag_key, c.artist_key, c.title_key, c.artist_name, c.title, c.rank FROM graph_tag_track c "
    "WHERE c.tag_key = ANY(CAST(:keys AS text[])) AND c.provider = ANY(CAST(:readable AS text[])) "
    f"AND {child_row_fresh('c', TAG_DUE, parent_table='graph_tag', key='tag_key')} "
    "ORDER BY c.tag_key, c.rank"
)
_NEVER_DUE = timedelta(days=36500)
# La radio `on_demand` no vence sola: `_read_progress` aplica `radio_regeneration_requested` a estas columnas.
_SELECT_MIXES = text(
    "SELECT id, kind, slot, origin, seed_key, current_generation, is_filling, next_due_at, generated_at, "
    "last_requested_at, (SELECT count(*) FROM mix_item mi WHERE mi.mix_id = mix.id "
    "AND mi.generation = mix.current_generation) AS item_count "
    "FROM mix WHERE user_id = :user_id"
)
_SELECT_ON_DEMAND = text(
    "SELECT kind, slot, origin, seed_key, seed_name, entry_kind, entry_ref FROM mix "
    "WHERE user_id = :user_id AND origin = 'on_demand' ORDER BY last_requested_at DESC, id"
)
# La pista de entrada de la radio: ya está en catálogo, y es la primera de la radio sin gastar resolución.
# Se resuelve a la pista **viva** (`COALESCE(merged_into_id, id)`) aquí y no en `_SELECT_ON_DEMAND`:
# `entry_ref` de una radio antigua conserva A, y este punto recibe el id ya sea el `entry_ref` de una pista o la
# pista elegida de un álbum (que `_SELECT_ALBUM_TRACKS` ya resolvía). Un solo salto a propósito: 0071 comprime las
# cadenas (`test_chain_is_compressed_to_one_hop`); si apareciera `TrackAlias` (no implementada) habría
# que revisar este sitio.
_SELECT_ENTRY_TRACK = text(
    "SELECT artist.name_normalized AS artist_key, track.title_normalized AS title_key FROM track AS requested "
    "JOIN track ON track.id = COALESCE(requested.merged_into_id, requested.id) "
    "JOIN artist ON artist.id = track.primary_artist_id WHERE requested.id = :track_id"
)
# Pistas de un álbum por posición (disco, pista); el worker sólo tiene estas cuatro columnas de `album_track`.
_SELECT_ALBUM_TRACKS = text(
    "SELECT COALESCE(t.merged_into_id, t.id) AS track_id FROM album_track "
    "JOIN track t ON t.id = album_track.track_id "
    "WHERE album_track.album_id = :album_id ORDER BY album_track.disc_no, album_track.track_no"
)
# Escuchas del usuario de esas pistas (el mismo `listen` que lee la semilla de la radio sugerida).
# Un solo salto a propósito (también en `_SELECT_ALBUM_TRACKS`): 0071 comprime las cadenas
# (`test_chain_is_compressed_to_one_hop`); con cadenas largas (p. ej. `TrackAlias`, no implementada)
# hay que revisar estos sitios.
# Se agrupa por la pista **viva** (`COALESCE(merged_into_id, id)`, un salto): las escuchas de una
# absorbida (A) se suman a las de su superviviente (B) aunque el álbum sólo liste B.
_SELECT_ALBUM_LISTENS = text(
    "SELECT COALESCE(t.merged_into_id, t.id) AS track_id, count(*) AS listens "
    "FROM listen JOIN track t ON t.id = listen.track_id "
    "WHERE listen.user_id = :user_id "
    "AND COALESCE(t.merged_into_id, t.id) = ANY(CAST(:track_ids AS uuid[])) "
    "GROUP BY COALESCE(t.merged_into_id, t.id)"
)
# Las dos últimas generaciones de cada mix del usuario, ya como clave de pista (convención de R2).
_SELECT_MIX_TRACKS = text(
    "SELECT mix.kind, mix.slot, mix.origin, mix.seed_key, mix_item.generation = mix.current_generation AS is_current, "
    "artist.name_normalized AS artist_key, track.title_normalized AS title_key "
    "FROM mix JOIN mix_item ON mix_item.mix_id = mix.id "
    "JOIN track ON track.id = mix_item.track_id JOIN artist ON artist.id = track.primary_artist_id "
    "WHERE mix.user_id = :user_id "
    "AND mix_item.generation BETWEEN mix.current_generation - 1 AND mix.current_generation"
)
_SELECT_FILLED = text(
    "SELECT mix.id, count(*) AS filled FROM mix JOIN mix_item "
    "ON mix_item.mix_id = mix.id AND mix_item.generation = mix.current_generation "
    "WHERE mix.user_id = :user_id AND mix.is_filling GROUP BY mix.id"
)


@dataclass(frozen=True, slots=True)
class GenerationSnapshot:
    similar: ProviderSimilar
    top_tracks: dict[str, tuple[TopTrack, ...]]
    discovery_excluded: frozenset[str]
    recent_tracks: dict[MixRef, frozenset[TrackKey]]
    recent_artists: frozenset[str]
    published_tracks: dict[MixRef, frozenset[TrackKey]]
    progress: dict[MixRef, MixProgress]
    #: `artist_key -> nombre canónico de Last.fm` de los artistas con pistas en `top_tracks`: lo que el proveedor busca.
    artist_names: dict[str, str] = field(default_factory=dict)
    #: Nombre y título de las pistas conocidas del usuario (`top_track`, `loved`, `recent_track`), para las que no
    #: están en `top_tracks`. Los likes no figuran: son pistas del catálogo y llegan con `track_id` por R2.
    signal_names: dict[TrackKey, tuple[str, str]] = field(default_factory=dict)
    #: `(artist_key, nombre)` del pool de Discovery, en el orden de `discovery_pool`: lo que el bucle de señales
    #: necesita para pedir sus `top_tracks`. Un artista sin nombre en `graph_similar_artist` no figura.
    discovery_pool: tuple[tuple[str, str], ...] = ()
    #: Etiquetas de las semillas (`artist.getTopTags`), para el Genre mix.
    artist_tags: dict[str, tuple[ArtistTag, ...]] = field(default_factory=dict)
    #: `tag.getTopTracks` en caché de las etiquetas de los géneros candidatos, y los nombres para buscarlas.
    tag_tracks: dict[str, tuple[TagTrack, ...]] = field(default_factory=dict)
    tag_track_names: dict[TrackKey, tuple[str, str]] = field(default_factory=dict)
    #: Escuchas por artista en los últimos 7 días, para la semilla de la radio sugerida.
    radio_recent_plays: dict[str, int] = field(default_factory=dict)
    #: Semilla de la radio sugerida vigente (se conserva hasta vencer) y la de la vencida (no se repite).
    held_radio_seed: str | None = None
    previous_radio_seed: str | None = None
    #: Radios `on_demand` del usuario: la tanda las compone aunque su artista no sea semilla del perfil.
    on_demand_radios: tuple[OnDemandRadio, ...] = ()
    #: Semillas de las radios `on_demand` cuyo grafo (`similar` y `top_tracks`) ya se leyó de algún proveedor
    #: legible, con datos o sin ellos: mientras falte, la radio no se da por «sin grafo».
    radio_graph_known: frozenset[str] = frozenset()
    #: Nombre con el que el proveedor listó a los similares de las semillas de radio, para pedir sus `top_tracks`.
    radio_similar_names: dict[str, str] = field(default_factory=dict)
    #: Semillas del perfil cuyo grafo de similares ya se leyó de algún proveedor legible: sin leer, no se
    #: sabe si un mix sembrado vencido dejó de ser candidato y no se borra (`unverifiable_seeded`).
    seed_graph_known: frozenset[str] = frozenset()
    #: Por capacidad: proveedores de cuyas filas se lee, a los que se puede pedir datos, y los que aportaron filas.
    readable: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: {c: GRAPH_PROVIDERS for c in GRAPH_CAPABILITIES}
    )
    fetchable: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: {c: GRAPH_PROVIDERS for c in GRAPH_CAPABILITIES}
    )
    contributing: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


class PostgresGenerationSnapshotStore:
    def __init__(self, engine: AsyncEngine, *, lastfm_key_configured: bool) -> None:
        self._engine = engine
        self._lastfm_key_configured = lastfm_key_configured

    async def load(
        self, user_id: UUID, profile: Profile, *, use_listening_history: bool, now: datetime | None = None
    ) -> GenerationSnapshot:
        now = now or datetime.now(UTC)
        async with self._engine.connect() as connection:
            gate = await read_gate_state(connection)
            access = graph_provider_access(graph_inputs(gate, lastfm_key_configured=self._lastfm_key_configured))
            seed_keys = [seed.artist_key for seed in profile.seeds]
            on_demand = await _read_on_demand_radios(
                connection, user_id, profile, use_listening_history=use_listening_history
            )
            radio_keys = [radio.seed.artist_key for radio in on_demand]
            readable = access.readable
            contributing: dict[str, tuple[str, ...]] = {}
            similar, contributing[SIMILAR_ARTISTS] = await _read_similar(
                connection, [*seed_keys, *radio_keys], readable[SIMILAR_ARTISTS]
            )
            radio_material_keys = {
                *radio_keys, *(key for radio_key in radio_keys for key in similar.neighbours(radio_key))
            }

            signals = await read_artist_signals(connection, user_id, use_listening_history=use_listening_history)
            excluded = discovery_excluded_artists(
                top_artist=signals.overall.keys() | signals.month.keys(),
                recent_artist=signals.recent,
                loved=[artist for artist, _ in signals.loved],
                likes=[artist for artist, _ in signals.likes],
                followed=signals.followed,
                listen=signals.local_listens,
                use_listening_history=use_listening_history,
            )
            pool = discovery_pool(profile, similar, excluded)
            pool_keys = [artist.artist_key for artist in pool]
            top_tracks, contributing[ARTIST_TOP_TRACKS] = await _read_top_tracks(
                connection, sorted({*seed_keys, *pool_keys, *radio_material_keys}), readable[ARTIST_TOP_TRACKS]
            )
            pool_names = await _read_pool_names(connection, pool_keys, readable[SIMILAR_ARTISTS])
            radio_similar_keys = sorted({key for radio_key in radio_keys for key in similar.neighbours(radio_key)})
            radio_similar_names = await _read_pool_names(connection, radio_similar_keys, readable[SIMILAR_ARTISTS])
            radio_graph_known = await _read_radio_graph_known(
                connection, radio_keys, readable=readable, fetchable=access.fetchable
            )
            seed_graph_known = await _read_similar_known(connection, seed_keys, readable[SIMILAR_ARTISTS])

            artist_names = await _read_artist_names(connection, sorted(top_tracks), readable[ARTIST_TOP_TRACKS])
            signal_names = await _read_signal_names(connection, user_id)
            published, recent = await _read_mix_tracks(connection, user_id)
            progress = await _read_progress(connection, user_id)
            artist_tags, contributing[ARTIST_TAGS] = await _read_artist_tags(
                connection, seed_keys, readable[ARTIST_TAGS]
            )
            genre_tag_keys = sorted({key for genre in select_genre_tags(profile, artist_tags) for key in genre.tag_keys})
            tag_tracks, tag_track_names, contributing[TAG_TRACKS] = await _read_tag_tracks(
                connection, genre_tag_keys, readable[TAG_TRACKS]
            )
            local_listens: dict[str, int] = {}
            if use_listening_history:  # apagado: `listen` ni se lee
                rows = await connection.execute(
                    _SELECT_LISTENS_SINCE, {"user_id": user_id, "since": now - RADIO_RECENT_WINDOW}
                )
                local_listens = {row.artist_key: row.listens for row in rows}
        held_radio_seed, previous_radio_seed = radio_seed_state(progress, now)
        return GenerationSnapshot(
            similar=similar,
            top_tracks=top_tracks,
            discovery_excluded=excluded,
            recent_tracks=recent,
            recent_artists=frozenset(artist for artist, _ in recent.get((DISCOVERY, 0), ())),
            published_tracks=published,
            progress=progress,
            artist_names=artist_names,
            signal_names=signal_names,
            discovery_pool=tuple((key, pool_names[key]) for key in pool_keys if key in pool_names),
            artist_tags=artist_tags,
            tag_tracks=tag_tracks,
            tag_track_names=tag_track_names,
            radio_recent_plays=recent_artist_plays(
                signals.recent, local_listens, use_listening_history=use_listening_history
            ),
            held_radio_seed=held_radio_seed,
            previous_radio_seed=previous_radio_seed,
            on_demand_radios=on_demand,
            radio_graph_known=radio_graph_known,
            radio_similar_names=radio_similar_names,
            seed_graph_known=seed_graph_known,
            readable=access.readable,
            fetchable=access.fetchable,
            contributing=contributing,
        )


def _graph_params(keys: list[str], readable: tuple[str, ...]) -> dict[str, Any]:
    return {"keys": keys, "readable": list(readable), "order": list(GRAPH_PROVIDERS), **GRACE_PARAMS}


async def _read_radio_graph_known(
    connection: AsyncConnection,
    artist_keys: list[str],
    *,
    readable: Mapping[str, tuple[str, ...]],
    fetchable: Mapping[str, tuple[str, ...]],
) -> frozenset[str]:
    if not artist_keys:
        return frozenset()
    rows = await connection.execute(
        _SELECT_RADIO_GRAPH_KNOWN,
        {
            "keys": artist_keys,
            "similar_readable": list(readable[SIMILAR_ARTISTS]),
            "top_tracks_readable": list(readable[ARTIST_TOP_TRACKS]),
            **GRACE_PARAMS,
        },
    )
    return known_radio_graph(rows.mappings(), fetchable)


async def _read_similar_known(
    connection: AsyncConnection, artist_keys: list[str], readable: tuple[str, ...]
) -> frozenset[str]:
    if not artist_keys or not readable:
        return frozenset()
    rows = await connection.execute(
        _SELECT_SIMILAR_KNOWN, {"keys": artist_keys, "readable": list(readable), **GRACE_PARAMS}
    )
    return frozenset(row.artist_key for row in rows)


async def _read_album_entry_track(
    connection: AsyncConnection, user_id: UUID, album_id: UUID, *, use_listening_history: bool
) -> UUID | None:
    """La pista de entrada de una radio pedida desde un álbum. Con el historial apagado `listen` no se lee."""
    # Ya vienen resueltas a la viva; si el álbum lista A y B, B sale una sola vez (primera posición).
    track_ids = list(
        dict.fromkeys(row.track_id for row in await connection.execute(_SELECT_ALBUM_TRACKS, {"album_id": album_id}))
    )
    listens: dict[UUID, int] = {}
    if use_listening_history and track_ids:
        rows = await connection.execute(_SELECT_ALBUM_LISTENS, {"user_id": user_id, "track_ids": track_ids})
        listens = {row.track_id: row.listens for row in rows}
    return choose_album_entry_track([(track_id, listens.get(track_id, 0)) for track_id in track_ids])


async def _read_on_demand_radios(
    connection: AsyncConnection, user_id: UUID, profile: Profile, *, use_listening_history: bool
) -> tuple[OnDemandRadio, ...]:
    """Las radios `on_demand` con su semilla y su pista de entrada (la pista, o la elegida del álbum)."""
    weights = {seed.artist_key: seed.weight for seed in profile.seeds}
    radios: list[OnDemandRadio] = []
    for row in (await connection.execute(_SELECT_ON_DEMAND, {"user_id": user_id})).mappings():
        entry_key: TrackKey | None = None
        entry_track_id = row["entry_ref"]
        if row["entry_kind"] == RadioEntryKind.ALBUM.value and entry_track_id is not None:
            entry_track_id = await _read_album_entry_track(
                connection, user_id, entry_track_id, use_listening_history=use_listening_history
            )
        if row["entry_kind"] in (RadioEntryKind.TRACK.value, RadioEntryKind.ALBUM.value) and entry_track_id is not None:
            entry = (await connection.execute(_SELECT_ENTRY_TRACK, {"track_id": entry_track_id})).mappings().first()
            if entry is not None:
                entry_key = (entry["artist_key"], entry["title_key"])
        seed = Seed(row["seed_key"], row["seed_name"], weights.get(row["seed_key"], 1), can_expand=True)
        radios.append(OnDemandRadio(seeded_ref(row["kind"], row["origin"], row["seed_key"]), seed, entry_key))
    return tuple(radios)


async def _read_artist_tags(
    connection: AsyncConnection, artist_keys: list[str], readable: tuple[str, ...]
) -> tuple[dict[str, tuple[ArtistTag, ...]], tuple[str, ...]]:
    if not artist_keys or not readable:
        return {}, ()
    rows = (await connection.execute(_SELECT_ARTIST_TAGS, _graph_params(artist_keys, readable))).mappings().all()
    return fold_artist_tags(rows), contributing_of(row["provider"] for row in rows)


async def _read_tag_tracks(
    connection: AsyncConnection, tag_keys: list[str], readable: tuple[str, ...]
) -> tuple[dict[str, tuple[TagTrack, ...]], dict[TrackKey, tuple[str, str]], tuple[str, ...]]:
    if not tag_keys or not readable:
        return {}, {}, ()
    rows = (await connection.execute(_SELECT_TAG_TRACKS, _graph_params(tag_keys, readable))).mappings().all()
    tracks, names = fold_tag_tracks(rows)
    return tracks, names, contributing_of(row["provider"] for row in rows)


async def _read_pool_names(
    connection: AsyncConnection, artist_keys: list[str], readable: tuple[str, ...]
) -> dict[str, str]:
    if not artist_keys or not readable:
        return {}
    rows = await connection.execute(_SELECT_POOL_NAMES, _graph_params(artist_keys, readable))
    return {row["similar_key"]: row["similar_name"] for row in rows.mappings()}


async def _read_artist_names(
    connection: AsyncConnection, artist_keys: list[str], readable: tuple[str, ...]
) -> dict[str, str]:
    if not artist_keys or not readable:
        return {}
    rows = await connection.execute(_SELECT_ARTIST_NAMES, _graph_params(artist_keys, readable))
    return {row["artist_key"]: row["artist_name"] for row in rows.mappings()}


async def _read_signal_names(connection: AsyncConnection, user_id: UUID) -> dict[TrackKey, tuple[str, str]]:
    rows = await connection.execute(_SELECT_SIGNAL_NAMES, {"user_id": user_id})
    return {(row["artist_key"], row["title_key"]): (row["artist_name"], row["title"]) for row in rows.mappings()}


async def _read_similar(
    connection: AsyncConnection, artist_keys: list[str], readable: tuple[str, ...]
) -> tuple[ProviderSimilar, tuple[str, ...]]:
    if not artist_keys or not readable:
        return ProviderSimilar(by_provider={}), ()
    rows = (await connection.execute(_SELECT_SIMILAR, _graph_params(artist_keys, readable))).mappings().all()
    return fold_similar(rows), contributing_of(row["provider"] for row in rows)


async def _read_top_tracks(
    connection: AsyncConnection, artist_keys: list[str], readable: tuple[str, ...]
) -> tuple[dict[str, tuple[TopTrack, ...]], tuple[str, ...]]:
    if not artist_keys or not readable:
        return {}, ()
    rows = (await connection.execute(_SELECT_TOP_TRACKS, _graph_params(artist_keys, readable))).mappings().all()
    return fold_top_tracks(rows), contributing_of(row["provider"] for row in rows)


def _mix_ref(row: Mapping[str, Any]) -> MixRef:
    """La identidad del mix: por semilla si la tiene (slot 0 en todos los sembrados), si no por `(kind, slot)`."""
    if row["seed_key"] is None:
        return (row["kind"], row["slot"])
    return seeded_ref(row["kind"], row["origin"], row["seed_key"])


async def _read_mix_tracks(
    connection: AsyncConnection, user_id: UUID
) -> tuple[dict[MixRef, frozenset[TrackKey]], dict[MixRef, frozenset[TrackKey]]]:
    published: dict[MixRef, set[TrackKey]] = defaultdict(set)
    recent: dict[MixRef, set[TrackKey]] = defaultdict(set)
    for row in (await connection.execute(_SELECT_MIX_TRACKS, {"user_id": user_id})).mappings():
        ref = _mix_ref(row)
        key =(row["artist_key"], row["title_key"])
        recent[ref].add(key)
        if row["is_current"]:
            published[ref].add(key)
    return (
        {ref: frozenset(keys) for ref, keys in published.items()},
        {ref: frozenset(keys) for ref, keys in recent.items()},
    )


async def _read_progress(connection: AsyncConnection, user_id: UUID) -> dict[MixRef, MixProgress]:
    params = {"user_id": user_id}
    filled = {row["id"]: row["filled"] for row in (await connection.execute(_SELECT_FILLED, params)).mappings()}
    return {
        _mix_ref(row): _mix_progress(row, filled.get(row["id"], 0))
        for row in (await connection.execute(_SELECT_MIXES, params)).mappings()
    }


def _mix_progress(row: Mapping[str, Any], filled: int) -> MixProgress:
    if row["origin"] != "on_demand":
        return MixProgress(published=True, filled=filled, due_at=row["next_due_at"], full=not row["is_filling"])
    requested = row["last_requested_at"] is not None and radio_regeneration_requested(
        next_due_at=row["next_due_at"],
        generated_at=row["generated_at"],
        last_requested_at=row["last_requested_at"],
        item_count=row["item_count"],
        is_filling=row["is_filling"],
    )
    # La radio `on_demand` no vence sola: sin petición posterior su plazo queda lejos.
    due_at = row["generated_at"] if requested else row["generated_at"] + _NEVER_DUE
    return MixProgress(
        published=True, filled=filled, due_at=due_at, full=not row["is_filling"], regeneration_requested=requested
    )
