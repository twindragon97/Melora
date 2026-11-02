"""Perfil puro del generador de mixes (M23b S4, spec m23b-generation §3.1).

Datos de entrada a datos de salida: sin base, sin red y sin reloj. La lectura desde la base es otra pieza.

Reglas:
- `peso(a)` es el de M23a (`artist_weight`, `max` y no suma; DM-8).
- Semillas: las `seed_count` de mayor peso; en un empate, por `artist_key`. Peso 0 no es semilla.
- Locales: suben el peso y aportan pistas conocidas, pero un artista sólo local (sin ninguna señal de
  Last.fm) no pide similares: la semilla lleva `can_expand = False`.
- `use_listening_history = false` (D-304.2): `listen` no se lee en absoluto (ni peso, ni conocidas, ni
  familiaridad). Likes y seguidos siguen contando.
- Conocidas: unión por `(artist_key, title_key)` de top_track, loved, recent_track, likes y, con el
  interruptor, listen.
- `familiaridad`: el mayor de playcount de top_track, escuchas recientes y, con el interruptor, listen
  (`max`, no suma; DM-8).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from melora.lastfm.readiness_inputs import merge_artist_counts, union_explicit
from melora.lastfm.readiness_policy import artist_weight

DEFAULT_SEED_COUNT = 25

TrackKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class Seed:
    artist_key: str
    name: str
    weight: int
    #: Tiene alguna señal de Last.fm; un artista sólo local no pide similares.
    can_expand: bool


@dataclass(frozen=True, slots=True)
class Profile:
    seeds: tuple[Seed, ...]
    known_tracks: frozenset[TrackKey]
    track_familiarity: Mapping[TrackKey, int]

    def familiarity(self, artist_key: str, title_key: str) -> int:
        return self.track_familiarity.get((artist_key, title_key), 0)


def build_profile(
    *,
    use_listening_history: bool,
    artist_names: Mapping[str, str],
    lastfm_overall: Mapping[str, int],
    lastfm_month: Mapping[str, int],
    lastfm_recent_30d: Mapping[str, int],
    local_listens: Mapping[str, int],
    loved: Iterable[TrackKey],
    likes: Iterable[TrackKey],
    followed: Iterable[str],
    top_track_playcounts: Mapping[TrackKey, int],
    recent_track_plays: Mapping[TrackKey, int],
    listen_playcounts: Mapping[TrackKey, int],
    seed_count: int = DEFAULT_SEED_COUNT,
) -> Profile:
    loved = set(loved)
    likes = set(likes)
    # Con el interruptor apagado `listen` no se lee en absoluto.
    local_by_artist = local_listens if use_listening_history else {}
    local_by_track = listen_playcounts if use_listening_history else {}

    counts = merge_artist_counts(
        overall=lastfm_overall,
        month=lastfm_month,
        recent_30d=lastfm_recent_30d,
        local_listens=local_by_artist,
        explicit=union_explicit(loved, likes),
        followed=followed,
    )
    keys = sorted({*lastfm_overall, *lastfm_month, *lastfm_recent_30d, *local_by_artist,
                   *(a for a, _ in union_explicit(loved, likes)), *followed})
    # `merge_artist_counts` devuelve un elemento por clave ordenada, en el mismo orden que `keys`.
    weighted = [(key, artist_weight(artist, use_listening_history)) for key, artist in zip(keys, counts, strict=True)]
    ranked = sorted((item for item in weighted if item[1] > 0), key=lambda item: (-item[1], item[0]))

    lastfm_signal_artists = (
        {key for key, plays in lastfm_overall.items() if plays > 0}
        | {key for key, plays in lastfm_month.items() if plays > 0}
        | {key for key, plays in lastfm_recent_30d.items() if plays > 0}
        | {artist for artist, _ in top_track_playcounts}
        | {artist for artist, _ in loved}
        | {artist for artist, _ in recent_track_plays}
    )
    seeds = tuple(
        Seed(key, artist_names.get(key, key), weight, key in lastfm_signal_artists)
        for key, weight in ranked[: max(seed_count, 0)]
    )

    familiarity_sources = (top_track_playcounts, recent_track_plays, local_by_track)
    known = {*top_track_playcounts, *loved, *recent_track_plays, *likes, *local_by_track}
    familiarity = {
        track: max(source.get(track, 0) for source in familiarity_sources) for track in known
    }
    return Profile(seeds=seeds, known_tracks=frozenset(known), track_familiarity=familiarity)
