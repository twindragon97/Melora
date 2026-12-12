"""Relleno puro por etiquetas.

Sin base, sin red y sin reloj. Propone pistas por clave `(artist_key, title_key)`; no las resuelve.

Regla:
- Etiquetas: las `TAG_FILL_TAGS` con mayor `Σ count(s,t) · peso(s)` sobre las semillas dadas (las del
  grupo en Daily, todas en Discovery), según `artist.getTopTags`. Desempate por clave. Una etiqueta de
  un artista que no es semilla no cuenta. `TAG_FILL_DENYLIST` queda fuera (comparada normalizada).
- Material: `tag.getTopTracks` de cada etiqueta. Turnos entre etiquetas, en su orden, y dentro de cada
  una por `rank` de Last.fm.
- Fuera: pistas ya en el mix, conocidas y repetidas; `shared_with_other_mixes` mientras quede cupo;
  artistas por encima del tope; y `excluded_artists` (en Discovery, los conocidos; en Daily
  va vacío).
- Hasta dónde: como mucho `TAG_FILL_UP_TO` pistas en el mix, no `DEFAULT_TARGET`. Quien orquesta
  calcula cuántas faltan y las pasa en `limit` (puede pedir más que los huecos porque algunas no se
  resolverán). Cuándo se rellena también lo decide quien orquesta.

Es lo popular de una etiqueta, no algo personal: por eso es relleno y no material normal.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from melora.catalog.normalization import normalize_name
from melora.personalization.assembly import DEFAULT_MAX_SHARED
from melora.personalization.graph_provider_access import LASTFM
from melora.personalization.profile import Seed, TrackKey
from melora.personalization.provider_merge import merge_ranked, provider_index

TAG_FILL_TAGS = 3
TAG_FILL_UP_TO = 12
#: De uso, no de estilo (suposición propia).
TAG_FILL_DENYLIST: tuple[str, ...] = ("seen live",)


@dataclass(frozen=True, slots=True)
class ArtistTag:
    tag_key: str
    count: int
    #: Nombre tal como lo devuelve Last.fm; `tag.getTopTracks` pide el nombre, no la clave. Vacío = no
    #: conocido (los llamadores anteriores no lo pasaban).
    tag_name: str = ""
    provider: str = LASTFM


@dataclass(frozen=True, slots=True)
class TagTrack:
    artist_key: str
    title_key: str
    rank: int
    provider: str = LASTFM


def choose_fill_tags(
    seeds: Sequence[Seed],
    artist_tags: Mapping[str, Sequence[ArtistTag]],
    *,
    count: int = TAG_FILL_TAGS,
    denylist: Collection[str] = TAG_FILL_DENYLIST,
) -> tuple[str, ...]:
    denied = {normalize_name(name) for name in denylist}
    # Los `count` de proveedores distintos están en escalas distintas (peso 0-100 frente a votos), así que
    # no se suman entre proveedores: cada uno se ordena aparte y las listas se intercalan por turnos.
    scores: dict[str, dict[str, int]] = {}
    for seed in seeds:
        for tag in artist_tags.get(seed.artist_key, ()):
            if tag.tag_key in denied:
                continue
            provider_scores = scores.setdefault(tag.provider, {})
            provider_scores[tag.tag_key] = provider_scores.get(tag.tag_key, 0) + tag.count * seed.weight
    per_provider = [
        sorted(scores[provider], key=lambda key, s=scores[provider]: (-s[key], key))
        for provider in sorted(scores, key=provider_index)
    ]
    return merge_ranked(per_provider, key=lambda tag_key: tag_key)[:count]


def _queue(
    tracks: Sequence[TagTrack], known_tracks: Collection[TrackKey], excluded_artists: Collection[str]
) -> list[TrackKey]:
    ordered = sorted(tracks, key=lambda t: (t.rank, t.artist_key, t.title_key))
    return [
        (t.artist_key, t.title_key)
        for t in ordered
        if (t.artist_key, t.title_key) not in known_tracks and t.artist_key not in excluded_artists
    ]


def select_tag_fill(
    tags: Sequence[str],
    tag_top_tracks: Mapping[str, Sequence[TagTrack]],
    *,
    known_tracks: Collection[TrackKey],
    excluded_artists: Collection[str] = frozenset(),
    already_in_mix: Collection[TrackKey] = frozenset(),
    shared_with_other_mixes: Collection[TrackKey] = frozenset(),
    max_shared: int = DEFAULT_MAX_SHARED,
    max_tracks_per_artist: int,
    limit: int,
) -> tuple[TrackKey, ...]:
    pending = [_queue(tag_top_tracks.get(tag, ()), known_tracks, excluded_artists) for tag in tags]
    taken_per_artist: dict[str, int] = {}
    for artist_key, _ in already_in_mix:
        taken_per_artist[artist_key] = taken_per_artist.get(artist_key, 0) + 1
    seen: set[TrackKey] = set(already_in_mix)
    shared_used = sum(1 for track in already_in_mix if track in shared_with_other_mixes)
    chosen: list[TrackKey] = []

    progressed = True
    while progressed and len(chosen) < limit:
        progressed = False
        for queue in pending:
            if len(chosen) >= limit:
                break
            while queue:
                track = queue.pop(0)
                artist_key = track[0]
                if track in seen or taken_per_artist.get(artist_key, 0) >= max_tracks_per_artist:
                    continue
                if track in shared_with_other_mixes:
                    if shared_used >= max_shared:
                        continue
                    shared_used += 1
                chosen.append(track)
                seen.add(track)
                taken_per_artist[artist_key] = taken_per_artist.get(artist_key, 0) + 1
                progressed = True
                break
    return tuple(chosen)
