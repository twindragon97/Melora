"""Selector puro de los candidatos de Discovery (M23b S7b, spec m23b-generation §3.4).

Sin base, sin red y sin reloj. Propone pistas por clave `(artist_key, title_key)`; no las resuelve.

- Artistas: similares de un salto de todas las semillas, por `Σ match · peso` con suelo. Se excluye todo
  artista que el usuario ya tiene: `top_artist`, `recent_artist`, loved, likes, seguidos y, con el
  interruptor `use_listening_history` encendido, `listen` (DM-26). Las semillas se excluyen siempre.
- Material: los `DISCOVERY_ARTIST_POOL` mejores; de cada uno, sus `DISCOVERY_TOP_RANK` primeras de
  `artist.getTopTracks` por `rank` que el usuario no conozca.
- Por turnos, un artista a la vez y cada uno con su pista más representativa, hasta `DISCOVERY_TARGET`.
- Rotación DM-54: los artistas de las dos generaciones anteriores van detrás de los que no salieron, y
  las pistas recientes al final de su cola.

La promesa de pistas «no oídas» de Spotify sólo aparece en una guía de terceros; la fuente oficial dice
«enfocado a primeras escuchas». Por eso aquí es una exclusión por nuestros datos, no una garantía.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from melora.personalization.assembly import (
    DISCOVERY_MAX_TRACKS_PER_ARTIST,
    DEFAULT_MAX_SHARED,
    assemble,
)
from melora.personalization.profile import Profile, TrackKey
from melora.personalization.scoring import MATCH_FLOOR, ScoredArtist, SimilarGraph, score_similar_artists

DISCOVERY_ARTIST_POOL = 40
DISCOVERY_TOP_RANK = 10
DISCOVERY_TARGET = 25

TopTracks = Mapping[str, Sequence[tuple[str, int]]]


def discovery_excluded_artists(
    *,
    top_artist: Collection[str],
    recent_artist: Collection[str],
    loved: Collection[str],
    likes: Collection[str],
    followed: Collection[str],
    listen: Collection[str],
    use_listening_history: bool,
) -> frozenset[str]:
    excluded = set(top_artist) | set(recent_artist) | set(loved) | set(likes) | set(followed)
    if use_listening_history:
        excluded |= set(listen)
    return frozenset(excluded)


def discovery_pool(
    profile: Profile,
    similar: SimilarGraph,
    excluded: Collection[str],
    *,
    pool_size: int = DISCOVERY_ARTIST_POOL,
    match_floor: float = MATCH_FLOOR,
) -> tuple[ScoredArtist, ...]:
    seed_keys = {seed.artist_key for seed in profile.seeds}
    scored = score_similar_artists(
        profile.seeds, similar, excluded=seed_keys | set(excluded), match_floor=match_floor
    )
    return scored[:pool_size]


def _queues(
    profile: Profile, pool: Sequence[ScoredArtist], top_tracks: TopTracks, top_rank: int
) -> dict[str, list[TrackKey]]:
    queues: dict[str, list[TrackKey]] = {}
    for artist in pool:
        key = artist.artist_key
        ranked = sorted(
            (item for item in top_tracks.get(key, ()) if item[1] <= top_rank),
            key=lambda item: (item[1], item[0]),
        )
        queues[key] = [
            (key, title_key) for title_key, _ in ranked if (key, title_key) not in profile.known_tracks
        ]
    return queues


def select_discovery(
    profile: Profile,
    similar: SimilarGraph,
    top_tracks: TopTracks,
    excluded: Collection[str],
    *,
    recent_tracks: Collection[TrackKey] = frozenset(),
    recent_artists: Collection[str] = frozenset(),
    shared_with_other_mixes: Collection[TrackKey] = frozenset(),
    max_shared: int = DEFAULT_MAX_SHARED,
    excluded_tracks: Collection[TrackKey] = frozenset(),
    target: int = DISCOVERY_TARGET,
    pool_size: int = DISCOVERY_ARTIST_POOL,
    top_rank: int = DISCOVERY_TOP_RANK,
    match_floor: float = MATCH_FLOOR,
) -> tuple[TrackKey, ...]:
    pool = discovery_pool(profile, similar, excluded, pool_size=pool_size, match_floor=match_floor)
    return assemble(
        pool,
        _queues(profile, pool, top_tracks, top_rank),
        recent_tracks=recent_tracks,
        recent_artists=recent_artists,
        rotate_artists=True,
        target=target,
        max_tracks_per_artist=DISCOVERY_MAX_TRACKS_PER_ARTIST,
        shared_with_other_mixes=shared_with_other_mixes,
        max_shared=max_shared,
        excluded=excluded_tracks,
    )
