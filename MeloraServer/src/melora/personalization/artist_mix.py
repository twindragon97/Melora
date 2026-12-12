"""Selector puro del Artist mix «<Artista> Mix».

Sin base, sin red y sin reloj. Propone pistas por clave `(artist_key, title_key)`; no las resuelve.

- Semillas: de las semillas del perfil, las `artist_mix_max` de mayor `peso(a)` que tengan grafo
  (>= `MIN_SIMILARS_TO_GROUP` similares en caché), sin repetir artista. Spotify elige «los que más escuchas».
- Material: `ARTIST_MIX_SEED_SHARE` (40 %) del propio artista, conocidas por `familiaridad` y luego
  `artist.getTopTracks` por `rank`; el resto, de sus similares de un salto con suelo, por `match(semilla, a)`.
- Tope por artista: 10 la semilla y 2 cada similar.
- Rotación y reglas de diversidad: las de `assemble`.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from melora.personalization.assembly import (
    ARTIST_SEED_MAX_TRACKS,
    ARTIST_SIMILAR_MAX_TRACKS,
    DEFAULT_MAX_SHARED,
    DEFAULT_TARGET,
    SHARE_CYCLE,
    assemble,
    interleave_by_share,
)
from melora.personalization.daily_groups import MIN_SIMILARS_TO_GROUP
from melora.personalization.profile import Profile, Seed, TrackKey
from melora.personalization.scoring import (
    MATCH_FLOORS,
    ScoredArtist,
    SimilarInput,
    provider_similar,
    rank_similar_artists,
)

#: 3 por defecto, hasta 6.
ARTIST_MIX_MAX = 3
ARTIST_MIX_MAX_LIMIT = 6
ARTIST_MIX_SEED_SHARE = 0.4

TopTracks = Mapping[str, Sequence[tuple[str, int]]]


def select_artist_seeds(
    profile: Profile, similar: SimilarInput, *, artist_mix_max: int = ARTIST_MIX_MAX
) -> tuple[Seed, ...]:
    """Las semillas de los Artist mix, de mayor a menor peso (ese es su `display_order`).

    Basta con que la unión de vecinos de todos los proveedores llegue al mínimo; no se comparan puntuaciones.
    """
    providers = provider_similar(similar)
    limit = min(max(artist_mix_max, 0), ARTIST_MIX_MAX_LIMIT)
    ranked = sorted(profile.seeds, key=lambda seed: (-seed.weight, seed.artist_key))
    chosen: list[Seed] = []
    seen: set[str] = set()
    for seed in ranked:
        if len(chosen) >= limit:
            break
        if seed.artist_key in seen or len(providers.neighbours(seed.artist_key)) < MIN_SIMILARS_TO_GROUP:
            continue
        seen.add(seed.artist_key)
        chosen.append(seed)
    return tuple(chosen)


def _seed_queue(profile: Profile, artist_key: str, top_tracks: TopTracks) -> list[TrackKey]:
    known = sorted(
        (track for track in profile.known_tracks if track[0] == artist_key),
        key=lambda track: (-profile.familiarity(*track), track[1]),
    )
    known_set = set(known)
    ranked = sorted(top_tracks.get(artist_key, ()), key=lambda item: (item[1], item[0]))
    return known + [(artist_key, title_key) for title_key, _ in ranked if (artist_key, title_key) not in known_set]


def _similar_queues(similar_artists: Sequence[ScoredArtist], top_tracks: TopTracks) -> dict[str, list[TrackKey]]:
    return {
        artist.artist_key: [
            (artist.artist_key, title_key)
            for title_key, _ in sorted(top_tracks.get(artist.artist_key, ()), key=lambda item: (item[1], item[0]))
        ]
        for artist in similar_artists
    }


def select_artist_mix(
    profile: Profile,
    seed: Seed,
    similar: SimilarInput,
    top_tracks: TopTracks,
    *,
    recent_tracks: Collection[TrackKey] = frozenset(),
    shared_with_other_mixes: Collection[TrackKey] = frozenset(),
    max_shared: int = DEFAULT_MAX_SHARED,
    excluded: Collection[TrackKey] = frozenset(),
    target: int = DEFAULT_TARGET,
    seed_share: float = ARTIST_MIX_SEED_SHARE,
    match_floors: Mapping[str, float] = MATCH_FLOORS,
) -> tuple[TrackKey, ...]:
    own = ScoredArtist(seed.artist_key, float(seed.weight))
    seed_tracks = assemble(
        [own],
        {seed.artist_key: _seed_queue(profile, seed.artist_key, top_tracks)},
        recent_tracks=recent_tracks,
        target=ARTIST_SEED_MAX_TRACKS,
        max_tracks_per_artist=ARTIST_SEED_MAX_TRACKS,
        shared_with_other_mixes=shared_with_other_mixes,
        max_shared=max_shared,
        excluded=excluded,
    )
    # Cada proveedor ordena por su `match` y las listas se intercalan por turnos: sus escalas no se comparan.
    similar_artists = rank_similar_artists(
        [seed], similar, excluded={seed.artist_key}, match_floors=match_floors
    )
    similar_tracks = assemble(
        similar_artists,
        _similar_queues(similar_artists, top_tracks),
        recent_tracks=recent_tracks,
        target=target,
        max_tracks_per_artist=ARTIST_SIMILAR_MAX_TRACKS,
        shared_with_other_mixes=shared_with_other_mixes,
        max_shared=max_shared,
        excluded=excluded,
    )
    return interleave_by_share(
        seed_tracks,
        similar_tracks,
        seed_per_cycle=round(seed_share * SHARE_CYCLE),
        target=target,
        shared_with_other_mixes=shared_with_other_mixes,
        max_shared=max_shared,
    )
