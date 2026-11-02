"""Selección pura de las Quick picks (M23b S13a, spec m23b-generation §3.8, DM-48). Diseño propio.

Sin base, sin red y sin reloj. Candidatos: las pistas de las colas de los Daily planificados que ya tienen
`track_id` (el llamador sólo pasa las que lo tienen en `track_ids`). Primero las que tienen audio y, si faltan, las
que necesitan Download; dentro de cada parte, el montaje por turnos entre artistas con tope por artista
(`assembly.assemble`), con la lista anterior al final de la cola de su artista. No repite lo publicado en los mixes
mientras queden al menos `QUICK_PICKS_SIZE` sin repetir; si no quedan, se admiten.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence

from melora.personalization.assembly import DAILY_MAX_TRACKS_PER_ARTIST, assemble
from melora.personalization.profile import TrackKey
from melora.personalization.scoring import ScoredArtist

QUICK_PICKS_SIZE = 10
#: Con menos de este número no se guarda nada y la sección no sale.
QUICK_PICKS_MIN = 4


def _assemble_part(
    keys: Sequence[TrackKey], previous_keys: Collection[TrackKey], target: int
) -> tuple[TrackKey, ...]:
    artists = list(dict.fromkeys(artist_key for artist_key, _ in keys))
    queues: dict[str, list[TrackKey]] = {artist_key: [] for artist_key in artists}
    for key in keys:
        queues[key[0]].append(key)
    return assemble(
        [ScoredArtist(artist_key=artist_key, score=0.0) for artist_key in artists],
        queues,
        recent_tracks=previous_keys,
        target=target,
        max_tracks_per_artist=DAILY_MAX_TRACKS_PER_ARTIST,
    )


def select_quick_picks(
    planned_daily: Sequence[Sequence[TrackKey]],
    track_ids: Mapping[TrackKey, uuid.UUID],
    has_audio: Collection[uuid.UUID],
    published_mix_tracks: Collection[uuid.UUID],
    previous: Sequence[uuid.UUID],
) -> tuple[uuid.UUID, ...]:
    eligible = [
        key for key in dict.fromkeys(key for queue in planned_daily for key in queue) if key in track_ids
    ]
    unpublished = [key for key in eligible if track_ids[key] not in published_mix_tracks]
    pool = unpublished if len({track_ids[key] for key in unpublished}) >= QUICK_PICKS_SIZE else eligible
    previous_ids = set(previous)
    previous_keys = {key for key in pool if track_ids[key] in previous_ids}

    chosen: list[uuid.UUID] = []
    for part in (
        [key for key in pool if track_ids[key] in has_audio],
        [key for key in pool if track_ids[key] not in has_audio],
    ):
        for key in _assemble_part(part, previous_keys, QUICK_PICKS_SIZE):
            if len(chosen) < QUICK_PICKS_SIZE and track_ids[key] not in chosen:
                chosen.append(track_ids[key])
    return tuple(chosen) if len(chosen) >= QUICK_PICKS_MIN else ()
