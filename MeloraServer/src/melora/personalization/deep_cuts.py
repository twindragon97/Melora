"""Selector puro de los candidatos de Deep Cuts.

Sin base, sin red y sin reloj. Propone pistas por clave `(artist_key, title_key)`; no las resuelve.

Deep Cuts es propio de Melora: Spotify no tiene un mix equivalente.

- Artistas: las semillas, por `peso(a)` (`score_own_artists`).
- Material: los puestos `DEEP_CUTS_RANK_FROM` a `DEEP_CUTS_RANK_TO` de `artist.getTopTracks`, por `rank`.
- Se excluyen las pistas que el usuario ya reproduce (`familiarity >= DEEP_CUTS_KNOWN_PLAYS`). Una pista
  con loved pero poco escuchada sí puede salir.
- Filtro de calidad: fuera los títulos de otra versión (directos, acústicas, karaoke, reediciones...);
  Release Radar hace lo mismo según la fuente oficial de Spotify.
- Sin relleno: la lista puede quedar corta; el mínimo de 12 lo decide quien publica.
- Rotación: las pistas recientes van al final de su cola. No se rotan artistas.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from melora.matching.text import TagKind, parse_title
from melora.personalization.assembly import (
    DEEP_CUTS_MAX_TRACKS_PER_ARTIST,
    DEFAULT_MAX_SHARED,
    DEFAULT_TARGET,
    assemble,
)
from melora.personalization.graph_provider_access import LASTFM
from melora.personalization.profile import Profile, TrackKey
from melora.personalization.scoring import score_own_artists

DEEP_CUTS_RANK_FROM = 11
DEEP_CUTS_RANK_TO = 50
DEEP_CUTS_KNOWN_PLAYS = 3

#: Versiones que no son «la» canción: Release Radar deja fuera reediciones, acústicas, karaoke y
#: directos; se añaden las parientes más cercanas (unplugged, instrumental, cover, tributo).
EXCLUDED_TITLE_TAGS = frozenset(
    {
        TagKind.LIVE,
        TagKind.ACOUSTIC,
        TagKind.UNPLUGGED,
        TagKind.KARAOKE,
        TagKind.REMASTER,
        TagKind.INSTRUMENTAL,
        TagKind.COVER,
        TagKind.TRIBUTE,
    }
)


@dataclass(frozen=True, slots=True)
class TopTrack:
    title: str
    title_key: str
    rank: int
    provider: str = LASTFM


TopTracks = Mapping[str, Sequence[TopTrack]]


def is_deep_cut_title(title: str) -> bool:
    return not (parse_title(title).tags & EXCLUDED_TITLE_TAGS)


def _queues(
    profile: Profile,
    artist_keys: Sequence[str],
    top_tracks: TopTracks,
    rank_from: int,
    rank_to: int,
    known_plays: int,
) -> dict[str, list[TrackKey]]:
    queues: dict[str, list[TrackKey]] = {}
    for key in artist_keys:
        ranked = sorted(
            (t for t in top_tracks.get(key, ()) if rank_from <= t.rank <= rank_to),
            key=lambda t: (t.rank, t.title_key),
        )
        queues[key] = [
            (key, t.title_key)
            for t in ranked
            if profile.familiarity(key, t.title_key) < known_plays and is_deep_cut_title(t.title)
        ]
    return queues


def select_deep_cuts(
    profile: Profile,
    top_tracks: TopTracks,
    *,
    recent_tracks: Collection[TrackKey] = frozenset(),
    shared_with_other_mixes: Collection[TrackKey] = frozenset(),
    max_shared: int = DEFAULT_MAX_SHARED,
    excluded: Collection[TrackKey] = frozenset(),
    target: int = DEFAULT_TARGET,
    rank_from: int = DEEP_CUTS_RANK_FROM,
    rank_to: int = DEEP_CUTS_RANK_TO,
    known_plays: int = DEEP_CUTS_KNOWN_PLAYS,
) -> tuple[TrackKey, ...]:
    artists = score_own_artists(profile.seeds)
    queues = _queues(
        profile, [a.artist_key for a in artists], top_tracks, rank_from, rank_to, known_plays
    )
    return assemble(
        artists,
        queues,
        recent_tracks=recent_tracks,
        rotate_artists=False,
        target=target,
        max_tracks_per_artist=DEEP_CUTS_MAX_TRACKS_PER_ARTIST,
        shared_with_other_mixes=shared_with_other_mixes,
        max_shared=max_shared,
        excluded=excluded,
    )
