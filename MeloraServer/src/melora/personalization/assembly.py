"""Montaje puro de la lista de un mix (M23b S6b, spec m23b-generation §3.2).

Sin base, sin red y sin reloj.

Regla común [DM-53]:
1. Los artistas llegan ordenados de mayor a menor puntuación (`personalization.scoring`).
2. Cada artista trae su cola de candidatos ya ordenada por quien llama: las conocidas por
   familiaridad y las demás por `rank` de Last.fm.
3. Rotación [DM-54]: lo que estuvo en las 2 generaciones anteriores del mismo mix pasa al final de
   su cola (orden relativo estable); sólo sale si no hay nada más. Con `rotate_artists` (Discovery),
   los artistas que salieron en esas generaciones van detrás de los que no, conservando el orden
   de puntuación dentro de cada grupo.
4. Por turnos: una pista de cada artista en cada vuelta, hasta `target` o hasta
   `max_tracks_per_artist` por artista.

Diversidad: se deduplica por `track_key = (artist_key, title_key)` dentro de la lista. Las pistas de
`shared_with_other_mixes` entran sólo mientras no se haya agotado `max_shared`; qué conjunto se pasa
lo decide quien orquesta la tanda. `catalog/normalization.py` (v1) no extrae variante, así que no hay
deduplicación por variante; la de `track_id` ocurre después de resolver y no es de este módulo.

El mínimo de pistas para publicar lo decide quien publica: aquí la lista puede ser más corta.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from melora.personalization.profile import TrackKey
from melora.personalization.scoring import ScoredArtist

DEFAULT_TARGET = 25
DAILY_MAX_TRACKS_PER_ARTIST = 3
DISCOVERY_MAX_TRACKS_PER_ARTIST = 2
DEEP_CUTS_MAX_TRACKS_PER_ARTIST = 2
#: Artist mix (m23c §4.2): 10 la semilla (40 % de 25) y 2 cada similar.
ARTIST_SEED_MAX_TRACKS = 10
ARTIST_SIMILAR_MAX_TRACKS = 2
#: Genre mix (m23c §4.3): 2 por artista.
GENRE_MAX_TRACKS_PER_ARTIST = 2
#: Radio sugerida (m23c §4.4): 10 la semilla, el 20 % de 50 de la radio `on_demand`; el reparto con la sugerida
#: (25) lo hace `interleave_by_share`, así que el tope vale para las dos. 2 cada similar.
RADIO_SEED_MAX_TRACKS = 10
RADIO_SIMILAR_MAX_TRACKS = 2
DEFAULT_MAX_SHARED = 1
#: Los huecos de un mix «semilla + similares» se reparten en ciclos de 5 (40 % = 2 y 3; 20 % = 1 y 4).
SHARE_CYCLE = 5


def _rotated_queue(queue: Sequence[TrackKey], recent_tracks: Collection[TrackKey]) -> list[TrackKey]:
    fresh = [track for track in queue if track not in recent_tracks]
    recent = [track for track in queue if track in recent_tracks]
    return fresh + recent


def _artist_order(
    artists: Sequence[ScoredArtist], recent_artists: Collection[str], rotate_artists: bool
) -> list[str]:
    keys = [artist.artist_key for artist in artists]
    if not rotate_artists:
        return keys
    return [key for key in keys if key not in recent_artists] + [
        key for key in keys if key in recent_artists
    ]


def assemble(
    artists: Sequence[ScoredArtist],
    queues: Mapping[str, Sequence[TrackKey]],
    *,
    recent_tracks: Collection[TrackKey] = frozenset(),
    recent_artists: Collection[str] = frozenset(),
    rotate_artists: bool = False,
    target: int = DEFAULT_TARGET,
    max_tracks_per_artist: int,
    shared_with_other_mixes: Collection[TrackKey] = frozenset(),
    max_shared: int = DEFAULT_MAX_SHARED,
    excluded: Collection[TrackKey] = frozenset(),
) -> tuple[TrackKey, ...]:
    """`excluded`: claves ya muertas (rechazadas, sin coincidencia o sin duración). Se saltan sin contar contra el
    tope por artista, `target` ni `max_shared`; si no, en una regeneración la rotación [DM-54] pone delante las
    frescas, que son justo las que fallaron, y las muertas se comen los huecos."""
    order = _artist_order(artists, recent_artists, rotate_artists)
    pending = {key: _rotated_queue(queues.get(key, ()), recent_tracks) for key in order}
    taken_per_artist = dict.fromkeys(order, 0)
    chosen: list[TrackKey] = []
    chosen_set: set[TrackKey] = set()
    shared_used = 0

    progressed = True
    while progressed and len(chosen) < target:
        progressed = False
        for key in order:
            if len(chosen) >= target:
                break
            queue = pending[key]
            while queue and taken_per_artist[key] < max_tracks_per_artist:
                track = queue.pop(0)
                if track in excluded or track in chosen_set:
                    continue
                if track in shared_with_other_mixes:
                    if shared_used >= max_shared:
                        continue
                    shared_used += 1
                chosen.append(track)
                chosen_set.add(track)
                taken_per_artist[key] += 1
                progressed = True
                break
    return tuple(chosen)


def interleave_by_share(
    seed_tracks: Sequence[TrackKey],
    similar_tracks: Sequence[TrackKey],
    *,
    seed_per_cycle: int,
    target: int,
    shared_with_other_mixes: Collection[TrackKey],
    max_shared: int,
) -> tuple[TrackKey, ...]:
    """Mezcla las pistas de la semilla y las de sus similares: `seed_per_cycle` de cada `SHARE_CYCLE` son de la semilla.

    Es el reparto de Artist (40 %) y Radio (20 %). Si a una parte no le quedan pistas, su hueco pasa a la otra.
    """
    pending = {"seed": list(seed_tracks), "similar": list(similar_tracks)}
    cycle = ["seed"] * seed_per_cycle + ["similar"] * (SHARE_CYCLE - seed_per_cycle)
    chosen: list[TrackKey] = []
    shared_used = 0
    while len(chosen) < target and (pending["seed"] or pending["similar"]):
        for part in cycle:
            if len(chosen) >= target:
                break
            queue = pending[part] or pending["similar" if part == "seed" else "seed"]
            while queue:
                track = queue.pop(0)
                if track in shared_with_other_mixes:
                    if shared_used >= max_shared:
                        continue
                    shared_used += 1
                chosen.append(track)
                break
    return tuple(chosen)
