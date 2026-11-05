"""Selector puro del Genre mix «<Género> Mix» (M23c S5, spec m23c-mixes §4.3).

Sin base, sin red y sin reloj. Propone pistas por clave `(artist_key, title_key)`; no las resuelve.

- Candidatas: `artist.getTopTags` de las semillas, puntuadas `Σ count · peso` por género canónico (`genre_vocabulary`:
  normalización, alias, exclusiones y cabeza de género). Se exige `GENRE_MIN_USER_ARTISTS` semillas con la etiqueta y se
  deduplican por Jaccard de semillas (`GENRE_MAX_ARTIST_OVERLAP`): queda la de más puntuación.
- Material: `GENRE_KNOWN_SHARE` (50 %) de conocidas de las semillas con la etiqueta por `familiaridad`; el resto de
  `tag.getTopTracks` en el orden de Last.fm. Tope `GENRE_MAX_TRACKS_PER_ARTIST` por artista en el conjunto.
- La deduplicación posterior por solape de pistas (`GENRE_MAX_TRACK_OVERLAP`) la hace quien planifica la tanda, porque
  compara mixes entre sí: aquí está `track_overlap`.
- Rotación DM-54 en las dos mitades: lo reciente va al final de su cola.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from melora.personalization.assembly import DEFAULT_TARGET, GENRE_MAX_TRACKS_PER_ARTIST, assemble
from melora.personalization.genre_vocabulary import GenreKey, canonical_genre, display_name
from melora.personalization.profile import Profile, TrackKey
from melora.personalization.scoring import ScoredArtist
from melora.personalization.tag_fill import ArtistTag, TagTrack, select_tag_fill

#: D-323: 3 por defecto, hasta 6.
GENRE_MIX_MAX = 3
GENRE_MIX_MAX_LIMIT = 6
GENRE_MIN_USER_ARTISTS = 2
GENRE_MAX_ARTIST_OVERLAP = 0.6
GENRE_MAX_TRACK_OVERLAP = 0.4
GENRE_KNOWN_SHARE = 0.5
#: Posiciones del ciclo de reparto entre conocidas y de etiqueta: 10 da el 50 % exacto, alternadas.
_CYCLE = 10


@dataclass(frozen=True, slots=True)
class GenreCandidate:
    genre_key: GenreKey
    #: Para el título: la variante más pesada de la etiqueta, con la grafía fijada si la hay.
    name: str
    score: int
    #: Semillas del usuario que aportan la etiqueta.
    seed_keys: frozenset[str]
    #: Las `tag_key` de Last.fm que dan este género, de más a menos peso: `tag.getTopTracks` se pide por ellas.
    tag_keys: tuple[str, ...]


def _jaccard(first: Collection[str], second: Collection[str]) -> float:
    union = len(set(first) | set(second))
    return len(set(first) & set(second)) / union if union else 0.0


def track_overlap(first: Sequence[TrackKey], second: Sequence[TrackKey]) -> float:
    """Fracción de pistas comunes respecto al mix más corto (m23c §4.3, «pistas comunes entre dos Genre mix»)."""
    shortest = min(len(set(first)), len(set(second)))
    return len(set(first) & set(second)) / shortest if shortest else 0.0


def select_genre_tags(
    profile: Profile,
    artist_tags: Mapping[str, Sequence[ArtistTag]],
    *,
    min_user_artists: int = GENRE_MIN_USER_ARTISTS,
    max_artist_overlap: float = GENRE_MAX_ARTIST_OVERLAP,
) -> tuple[GenreCandidate, ...]:
    """Géneros candidatos de mayor a menor puntuación, ya deduplicados por semillas; sin tope de cuántos quedan.

    El tope `genre_mix_max` y la deduplicación por pistas dependen del material montado y los aplica la tanda.
    """
    weights = {seed.artist_key: seed.weight for seed in profile.seeds}
    scores: dict[GenreKey, int] = {}
    contributors: dict[GenreKey, set[str]] = {}
    variants: dict[GenreKey, dict[str, list]] = {}
    for artist_key in sorted(weights):
        for tag in artist_tags.get(artist_key, ()):
            genre = canonical_genre(tag.tag_name or tag.tag_key)
            if genre is None:
                continue
            contribution = tag.count * weights[artist_key]
            scores[genre] = scores.get(genre, 0) + contribution
            contributors.setdefault(genre, set()).add(artist_key)
            variant = variants.setdefault(genre, {}).setdefault(tag.tag_key, [0, tag.tag_name or tag.tag_key])
            variant[0] += contribution

    ranked = sorted(
        (genre for genre in scores if len(contributors[genre]) >= min_user_artists),
        key=lambda genre: (-scores[genre], genre),
    )
    kept: list[GenreCandidate] = []
    for genre in ranked:
        if any(_jaccard(contributors[genre], other.seed_keys) >= max_artist_overlap for other in kept):
            continue
        by_weight = sorted(variants[genre].items(), key=lambda item: (-item[1][0], item[0]))
        kept.append(
            GenreCandidate(
                genre_key=genre,
                name=display_name(genre, by_weight[0][1][1]),
                score=scores[genre],
                seed_keys=frozenset(contributors[genre]),
                tag_keys=tuple(tag_key for tag_key, _ in by_weight),
            )
        )
    return tuple(kept)


def _known_queue(
    profile: Profile,
    candidate: GenreCandidate,
    recent_tracks: Collection[TrackKey],
    excluded: Collection[TrackKey],
    target: int,
) -> tuple[TrackKey, ...]:
    seeds = sorted(
        (seed for seed in profile.seeds if seed.artist_key in candidate.seed_keys),
        key=lambda seed: (-seed.weight, seed.artist_key),
    )
    queues = {
        seed.artist_key: sorted(
            (track for track in profile.known_tracks if track[0] == seed.artist_key),
            key=lambda track: (-profile.familiarity(*track), track[1]),
        )
        for seed in seeds
    }
    return assemble(
        [ScoredArtist(seed.artist_key, float(seed.weight)) for seed in seeds],
        queues,
        recent_tracks=recent_tracks,
        target=target,
        max_tracks_per_artist=GENRE_MAX_TRACKS_PER_ARTIST,
        excluded=excluded,
    )


def _tag_queue(
    profile: Profile,
    candidate: GenreCandidate,
    tag_tracks: Mapping[str, Sequence[TagTrack]],
    recent_tracks: Collection[TrackKey],
    excluded: Collection[TrackKey],
    target: int,
) -> tuple[TrackKey, ...]:
    blocked = profile.known_tracks | frozenset(excluded)
    fresh = select_tag_fill(
        candidate.tag_keys, tag_tracks,
        known_tracks=blocked | frozenset(recent_tracks),
        max_tracks_per_artist=GENRE_MAX_TRACKS_PER_ARTIST, limit=target,
    )
    if len(fresh) >= target:
        return fresh
    # Rotación: lo reciente sólo entra si no hay otra cosa.
    stale = select_tag_fill(
        candidate.tag_keys, tag_tracks,
        known_tracks=blocked, already_in_mix=fresh,
        max_tracks_per_artist=GENRE_MAX_TRACKS_PER_ARTIST, limit=target - len(fresh),
    )
    return fresh + stale


def _cycle(known_share: float) -> list[str]:
    """Reparto alternado: la posición es de las conocidas si el acumulado de su parte sube."""
    return [
        "known" if math.ceil((index + 1) * known_share) > math.ceil(index * known_share) else "tag"
        for index in range(_CYCLE)
    ]


def _merge(
    known: Sequence[TrackKey], tagged: Sequence[TrackKey], *, target: int, known_share: float
) -> tuple[TrackKey, ...]:
    pending = {"known": list(known), "tag": list(tagged)}
    chosen: list[TrackKey] = []
    per_artist: dict[str, int] = {}

    def take(queue: list[TrackKey]) -> bool:
        while queue:
            track = queue.pop(0)
            if track in chosen or per_artist.get(track[0], 0) >= GENRE_MAX_TRACKS_PER_ARTIST:
                continue
            chosen.append(track)
            per_artist[track[0]] = per_artist.get(track[0], 0) + 1
            return True
        return False

    cycle = _cycle(known_share)
    progressed = True
    while progressed and len(chosen) < target:
        progressed = False
        for part in cycle:
            if len(chosen) >= target:
                break
            # Si a una parte no le queda nada, su hueco pasa a la otra.
            other = "tag" if part == "known" else "known"
            progressed = take(pending[part]) or take(pending[other]) or progressed
    return tuple(chosen)


def select_genre_mix(
    profile: Profile,
    candidate: GenreCandidate,
    tag_tracks: Mapping[str, Sequence[TagTrack]],
    *,
    recent_tracks: Collection[TrackKey] = frozenset(),
    excluded: Collection[TrackKey] = frozenset(),
    target: int = DEFAULT_TARGET,
    known_share: float = GENRE_KNOWN_SHARE,
) -> tuple[TrackKey, ...]:
    """Las pistas candidatas del Genre mix, en orden. El solape con otros mixes lo limita quien planifica la tanda."""
    known = _known_queue(profile, candidate, recent_tracks, excluded, target)
    tagged = _tag_queue(profile, candidate, tag_tracks, recent_tracks, excluded, target)
    return _merge(known, tagged, target=target, known_share=known_share)
