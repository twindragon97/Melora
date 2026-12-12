"""Selector puro de la radio sugerida «<Artista> Radio».

Sin base, sin red y sin reloj (el instante llega como argumento). Propone pistas por clave
`(artist_key, title_key)`; no las resuelve. Lo reutiliza la radio `on_demand`: `select_radio_mix` sólo
necesita una semilla, no sabe de dónde viene.

- Semilla: la de más escuchas recientes con grafo, que no sea semilla de un Artist mix y distinta de la
  radio anterior si hay otra. Como la identidad es la semilla y la semilla rota, mientras la radio publicada no venza se
  conserva su semilla (`held`): sin eso, cada turno elegiría otra y publicaría una radio nueva por turno.
- Material: `RADIO_SEED_SHARE` (20 %) del propio artista y el resto de sus similares por `match`; dentro de cada
  artista, primero las no conocidas (radio premia lo desconocido), y luego las conocidas por `familiaridad`.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from melora.personalization.assembly import (
    DEFAULT_MAX_SHARED,
    DEFAULT_TARGET,
    RADIO_SEED_MAX_TRACKS,
    RADIO_SIMILAR_MAX_TRACKS,
    SHARE_CYCLE,
    assemble,
    interleave_by_share,
)
from melora.personalization.daily_groups import MIN_SIMILARS_TO_GROUP
from melora.personalization.mix_models import MixKind, MixOrigin
from melora.personalization.profile import Profile, Seed, TrackKey
from melora.personalization.scoring import (
    MATCH_FLOORS,
    ScoredArtist,
    SimilarInput,
    provider_similar,
    rank_similar_artists,
)

if TYPE_CHECKING:
    from melora.personalization.turn_queue import MixProgress

#: Una radio sugerida por defecto, hasta 3.
RADIO_SUGGESTED_MAX = 1
RADIO_SUGGESTED_MAX_LIMIT = 3
RADIO_SEED_SHARE = 0.2

TopTracks = Mapping[str, Sequence[tuple[str, int]]]


def recent_artist_plays(
    lastfm_recent: Mapping[str, int], local_listens: Mapping[str, int], *, use_listening_history: bool
) -> dict[str, int]:
    """Escuchas recientes por artista: Last.fm y, con el interruptor, `listen` (el mayor, no la suma).

    Local y Last.fm no se suman porque el scrobbling reenvía las escuchas locales a Last.fm. Con el interruptor
    apagado `local_listens` se ignora aunque llegue.
    """
    plays = dict(lastfm_recent)
    if use_listening_history:
        for artist_key, listens in local_listens.items():
            plays[artist_key] = max(plays.get(artist_key, 0), listens)
    return plays


def radio_seed_state(
    progress: Mapping[tuple[object, ...], MixProgress], now: datetime
) -> tuple[str | None, str | None]:
    """`(held, previous)`: la semilla de la radio sugerida vigente y la de la que ya venció.

    Una radio `system` vigente (sin vencer) conserva su semilla, se esté llenando o no; la vencida es la que se va a
    sustituir y por eso no debe repetirse. Que siga llenándose no la mantiene viva: con un grafo pequeño puede no
    llegar nunca al objetivo y entonces nunca rotaría.
    """
    held: str | None = None
    previous: str | None = None
    for ref, state in progress.items():
        if len(ref) != 4 or ref[0] != MixKind.RADIO.value or ref[2] != MixOrigin.SYSTEM.value:
            continue
        is_current = state.due_at is not None and state.due_at > now
        if is_current:
            held = str(ref[3])
        else:
            previous = str(ref[3])
    return held, previous


def select_radio_seed(
    seeds: Sequence[Seed],
    similar: SimilarInput,
    recent_plays: Mapping[str, int],
    *,
    excluded_keys: Collection[str] = frozenset(),
    held_key: str | None = None,
    previous_key: str | None = None,
) -> Seed | None:
    """La semilla de la radio, o `None` si no hay ninguna con escuchas recientes y grafo.

    `excluded_keys`: las semillas de Artist mix (sin esta exclusión «X Mix» y «X Radio» serían casi iguales).
    `previous_key` sólo se descarta si queda otra.
    """
    providers = provider_similar(similar)
    eligible = [
        seed
        for seed in seeds
        if seed.artist_key not in excluded_keys
        and len(providers.neighbours(seed.artist_key)) >= MIN_SIMILARS_TO_GROUP
    ]
    for seed in eligible:
        if seed.artist_key == held_key:
            return seed
    candidates = [seed for seed in eligible if recent_plays.get(seed.artist_key, 0) > 0]
    if len(candidates) > 1:
        candidates = [seed for seed in candidates if seed.artist_key != previous_key]
    if not candidates:
        return None
    return min(candidates, key=lambda seed: (-recent_plays[seed.artist_key], seed.artist_key))


def _unknown_first(profile: Profile, artist_key: str, top_tracks: TopTracks) -> list[TrackKey]:
    known = sorted(
        (track for track in profile.known_tracks if track[0] == artist_key),
        key=lambda track: (-profile.familiarity(*track), track[1]),
    )
    known_set = set(known)
    ranked = sorted(top_tracks.get(artist_key, ()), key=lambda item: (item[1], item[0]))
    unknown = [(artist_key, title_key) for title_key, _ in ranked if (artist_key, title_key) not in known_set]
    return unknown + known


def select_radio_mix(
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
    seed_share: float = RADIO_SEED_SHARE,
    match_floors: Mapping[str, float] = MATCH_FLOORS,
) -> tuple[TrackKey, ...]:
    seed_tracks = assemble(
        [ScoredArtist(seed.artist_key, float(seed.weight))],
        {seed.artist_key: _unknown_first(profile, seed.artist_key, top_tracks)},
        recent_tracks=recent_tracks,
        target=RADIO_SEED_MAX_TRACKS,
        max_tracks_per_artist=RADIO_SEED_MAX_TRACKS,
        shared_with_other_mixes=shared_with_other_mixes,
        max_shared=max_shared,
        excluded=excluded,
    )
    similar_artists = rank_similar_artists(
        [seed], similar, excluded={seed.artist_key}, match_floors=match_floors
    )
    similar_tracks = assemble(
        similar_artists,
        {artist.artist_key: _unknown_first(profile, artist.artist_key, top_tracks) for artist in similar_artists},
        recent_tracks=recent_tracks,
        target=target,
        max_tracks_per_artist=RADIO_SIMILAR_MAX_TRACKS,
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
