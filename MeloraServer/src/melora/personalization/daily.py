"""Selector puro de los candidatos de un Daily.

Sin base, sin red y sin reloj. Propone pistas por clave `(artist_key, title_key)`; no las resuelve.

Regla, para un grupo de semillas:
- Parte conocida: los artistas del grupo por `peso(a)`; de cada uno, sus pistas conocidas por `familiaridad`.
- Parte adyacente: los artistas del grupo por `peso(a)` y sus similares con `Σ match · peso` calculado
  sólo sobre las semillas del grupo (con suelo); de cada uno, las `DAILY_ADJACENT_TOP_RANK` primeras de
  `artist.getTopTracks` por `rank` que el usuario no conozca.
- Las dos partes se intercalan 3 a 2 (3 conocidas, 2 adyacentes): con objetivo 25 salen 15 y 10, que es
  el 60 % / 40 %. Si una parte no llega, la otra ocupa su sitio.
- El tope por artista (`DAILY_MAX_TRACKS_PER_ARTIST`), la deduplicación y el máximo de pistas compartidas
  con otros mixes valen sobre el Daily entero, sumando las dos partes.

El 60 % es propio de Melora: Spotify dice «canciones ya escuchadas más recomendaciones nuevas» pero no
publica proporción. La rotación de lo reciente la hace `assemble` en cada parte.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from melora.personalization.assembly import DAILY_MAX_TRACKS_PER_ARTIST, DEFAULT_MAX_SHARED, assemble
from melora.personalization.daily_groups import DailyGroup
from melora.personalization.profile import Profile, TrackKey
from melora.personalization.provider_merge import merge_ranked
from melora.personalization.scoring import (
    MATCH_FLOORS,
    SimilarInput,
    provider_similar,
    score_own_artists,
    score_similar_by_provider,
)

DAILY_KNOWN_SHARE = 0.6
DAILY_TARGET = 25
DAILY_ADJACENT_TOP_RANK = 10

TopTracks = Mapping[str, Sequence[tuple[str, int]]]


def _known_queues(profile: Profile, artist_keys: Collection[str]) -> dict[str, list[TrackKey]]:
    queues: dict[str, list[TrackKey]] = {key: [] for key in artist_keys}
    for artist_key, title_key in profile.known_tracks:
        if artist_key in queues:
            queues[artist_key].append((artist_key, title_key))
    for queue in queues.values():
        queue.sort(key=lambda track: (-profile.familiarity(*track), track[1]))
    return queues


def _adjacent_queues(
    profile: Profile, artist_keys: Collection[str], top_tracks: TopTracks, top_rank: int
) -> dict[str, list[TrackKey]]:
    queues: dict[str, list[TrackKey]] = {}
    for artist_key in artist_keys:
        ranked = sorted(
            (item for item in top_tracks.get(artist_key, ()) if item[1] <= top_rank),
            key=lambda item: (item[1], item[0]),
        )
        queues[artist_key] = [
            (artist_key, title_key)
            for title_key, _ in ranked
            if (artist_key, title_key) not in profile.known_tracks
        ]
    return queues


def _merge_interleaved(
    known: Sequence[TrackKey],
    adjacent: Sequence[TrackKey],
    *,
    known_per_cycle: int,
    adjacent_per_cycle: int,
    target: int,
    max_tracks_per_artist: int,
    shared_with_other_mixes: Collection[TrackKey],
    max_shared: int,
    excluded: Collection[TrackKey],
) -> tuple[TrackKey, ...]:
    pending = {"known": list(known), "adjacent": list(adjacent)}
    cycle = ["known"] * known_per_cycle + ["adjacent"] * adjacent_per_cycle
    chosen: list[TrackKey] = []
    chosen_set: set[TrackKey] = set()
    per_artist: dict[str, int] = {}
    shared_used = 0

    def take_from(queue: list[TrackKey]) -> TrackKey | None:
        nonlocal shared_used
        while queue:
            track = queue.pop(0)
            if track in excluded:
                continue
            if track in chosen_set or per_artist.get(track[0], 0) >= max_tracks_per_artist:
                continue
            if track in shared_with_other_mixes:
                if shared_used >= max_shared:
                    continue
                shared_used += 1
            return track
        return None

    while len(chosen) < target and (pending["known"] or pending["adjacent"]):
        for part in cycle:
            if len(chosen) >= target:
                break
            # Si lo que queda de la parte choca con el tope, el hueco pasa a la otra.
            other = "adjacent" if part == "known" else "known"
            track = take_from(pending[part])
            if track is None:
                track = take_from(pending[other])
            if track is None:
                continue
            chosen.append(track)
            chosen_set.add(track)
            per_artist[track[0]] = per_artist.get(track[0], 0) + 1
    return tuple(chosen)


def select_daily(
    profile: Profile,
    group: DailyGroup,
    similar: SimilarInput,
    top_tracks: TopTracks,
    *,
    recent_tracks: Collection[TrackKey] = frozenset(),
    shared_with_other_mixes: Collection[TrackKey] = frozenset(),
    max_shared: int = DEFAULT_MAX_SHARED,
    excluded: Collection[TrackKey] = frozenset(),
    target: int = DAILY_TARGET,
    known_share: float = DAILY_KNOWN_SHARE,
    adjacent_top_rank: int = DAILY_ADJACENT_TOP_RANK,
    match_floors: Mapping[str, float] = MATCH_FLOORS,
) -> tuple[TrackKey, ...]:
    group_seeds = [seed for seed in profile.seeds if seed.artist_key in group.seed_keys]
    own = score_own_artists(group_seeds)
    own_keys = {artist.artist_key for artist in own}

    # Cada proveedor ordena con su propia escala; entre proveedores sólo se intercala por turnos.
    per_provider = score_similar_by_provider(
        group_seeds, provider_similar(similar), excluded=own_keys, match_floors=match_floors
    )
    if per_provider:
        adjacent_artists = merge_ranked(
            [
                sorted(own + similar_artists, key=lambda artist: (-artist.score, artist.artist_key))
                for _, similar_artists in per_provider
            ],
            key=lambda artist: artist.artist_key,
        )
    else:
        adjacent_artists = own

    # Cada parte lleva reserva sobre el objetivo. El tope por artista y las pistas compartidas se aplican
    # otra vez al juntarlas, y lo que descarten se repone con el siguiente candidato válido de cualquiera.
    part_target = target * 2
    known_keys = [artist.artist_key for artist in own]
    known = assemble(
        own,
        _known_queues(profile, known_keys),
        recent_tracks=recent_tracks,
        target=part_target,
        max_tracks_per_artist=DAILY_MAX_TRACKS_PER_ARTIST,
        shared_with_other_mixes=shared_with_other_mixes,
        max_shared=max_shared,
        excluded=excluded,
    )
    adjacent = assemble(
        adjacent_artists,
        _adjacent_queues(
            profile, [artist.artist_key for artist in adjacent_artists], top_tracks, adjacent_top_rank
        ),
        recent_tracks=recent_tracks,
        target=part_target,
        max_tracks_per_artist=DAILY_MAX_TRACKS_PER_ARTIST,
        shared_with_other_mixes=shared_with_other_mixes,
        max_shared=max_shared,
        excluded=excluded,
    )

    known_per_cycle = round(known_share * 5)
    return _merge_interleaved(
        known,
        adjacent,
        known_per_cycle=known_per_cycle,
        adjacent_per_cycle=5 - known_per_cycle,
        target=target,
        max_tracks_per_artist=DAILY_MAX_TRACKS_PER_ARTIST,
        shared_with_other_mixes=shared_with_other_mixes,
        max_shared=max_shared,
        excluded=excluded,
    )
