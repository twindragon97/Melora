"""Puntuación pura de artistas de la regla común de los mixes.

Sin base, sin red y sin reloj. Los similares llegan como `artist_key -> {similar_key: match}`.

Regla:
- artista similar: `puntuación(a) = Σ match(s, a) · peso(s)` sobre las semillas `s` con
  `match(s, a) >= match_floor` (0,25). Por debajo del suelo el artista no entra, aunque falten candidatos.
- artista propio: `puntuación(a) = peso(a)`.
- Orden: mayor puntuación primero y, a igualdad, por clave.

Quien llama decide qué semillas cuentan (un grupo de Daily o todas) y qué artistas se excluyen
(p. ej. los conocidos en Discovery). Una semilla con `can_expand = False` no aporta similares.
El montaje de la lista (colas, rotación, turnos, tope por artista) no es de este módulo.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from melora.personalization.graph_provider_access import LASTFM, LISTENBRAINZ
from melora.personalization.profile import Seed
from melora.personalization.provider_merge import merge_ranked, provider_index

#: Suelo de `match` por proveedor: las escalas no son comparables, así que cada uno tiene el suyo.
MATCH_FLOORS: Mapping[str, float] = MappingProxyType({LASTFM: 0.25, LISTENBRAINZ: 0.5})
MATCH_FLOOR = MATCH_FLOORS[LASTFM]

SimilarGraph = Mapping[str, Mapping[str, float]]


@dataclass(frozen=True, slots=True)
class ScoredArtist:
    artist_key: str
    score: float


def _ordered(scores: Mapping[str, float]) -> tuple[ScoredArtist, ...]:
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return tuple(ScoredArtist(artist_key=key, score=score) for key, score in ranked)


def is_valid_match(match: float) -> bool:
    return math.isfinite(match) and 0.0 <= match <= 1.0


def score_similar_artists(
    seeds: Sequence[Seed],
    similar: SimilarGraph,
    *,
    excluded: Collection[str] = frozenset(),
    match_floor: float = MATCH_FLOOR,
) -> tuple[ScoredArtist, ...]:
    scores: dict[str, float] = {}
    for seed in seeds:
        if not seed.can_expand:
            continue
        for candidate, match in similar.get(seed.artist_key, {}).items():
            if candidate in excluded or not is_valid_match(match) or match < match_floor:
                continue
            scores[candidate] = scores.get(candidate, 0.0) + match * seed.weight
    return _ordered(scores)


@dataclass(frozen=True, slots=True)
class ProviderSimilar:
    """Grafos de similares por proveedor, sólo los legibles, siempre en el orden de `GRAPH_PROVIDERS`."""

    by_provider: Mapping[str, SimilarGraph]

    def __post_init__(self) -> None:
        ordered = sorted(self.by_provider, key=provider_index)
        object.__setattr__(
            self, "by_provider", {provider: self.by_provider[provider] for provider in ordered}
        )

    def graphs(self) -> tuple[tuple[str, SimilarGraph], ...]:
        return tuple(self.by_provider.items())

    def neighbours(self, artist_key: str, provider: str | None = None) -> frozenset[str]:
        """Unión de vecinos, sin puntuaciones: sólo dice que existen."""
        found: set[str] = set()
        for name, graph in self.graphs():
            if provider is None or name == provider:
                found.update(graph.get(artist_key, {}))
        return frozenset(found)


SimilarInput = SimilarGraph | ProviderSimilar


def provider_similar(similar: SimilarInput) -> ProviderSimilar:
    """Un dict plano es el grafo de Last.fm."""
    if isinstance(similar, ProviderSimilar):
        return similar
    return ProviderSimilar(by_provider={LASTFM: similar})


def score_similar_by_provider(
    seeds: Sequence[Seed],
    similar: SimilarInput,
    *,
    excluded: Collection[str] = frozenset(),
    match_floors: Mapping[str, float] = MATCH_FLOORS,
) -> tuple[tuple[str, tuple[ScoredArtist, ...]], ...]:
    """Una lista puntuada por proveedor. Un proveedor sin suelo da `KeyError`: falla cerrado."""
    return tuple(
        (
            provider,
            score_similar_artists(
                seeds, graph, excluded=excluded, match_floor=match_floors[provider]
            ),
        )
        for provider, graph in provider_similar(similar).graphs()
    )


def rank_similar_artists(
    seeds: Sequence[Seed],
    similar: SimilarInput,
    *,
    excluded: Collection[str] = frozenset(),
    match_floors: Mapping[str, float] = MATCH_FLOORS,
) -> tuple[ScoredArtist, ...]:
    """Listas de cada proveedor intercaladas por turnos.

    `ScoredArtist.score` de esta lista no es comparable entre elementos: cada uno viene de la escala de su
    proveedor. El orden es el del intercalado, no el de la puntuación.
    """
    per_provider = score_similar_by_provider(
        seeds, similar, excluded=excluded, match_floors=match_floors
    )
    return merge_ranked([scored for _, scored in per_provider], key=lambda item: item.artist_key)


def ranked_neighbours(
    similar: SimilarInput,
    artist_key: str,
    *,
    match_floors: Mapping[str, float] | None = None,
) -> tuple[str, ...]:
    """Vecinos de un artista: por proveedor (-match, clave), intercalados. Sin `match_floors` no hay suelo."""
    per_provider: list[list[str]] = []
    for provider, graph in provider_similar(similar).graphs():
        floor = None if match_floors is None else match_floors[provider]
        candidates = [
            (match, neighbour)
            for neighbour, match in graph.get(artist_key, {}).items()
            if is_valid_match(match) and (floor is None or match >= floor)
        ]
        candidates.sort(key=lambda item: (-item[0], item[1]))
        per_provider.append([neighbour for _, neighbour in candidates])
    return merge_ranked(per_provider, key=lambda neighbour: neighbour)


def score_own_artists(seeds: Sequence[Seed]) -> tuple[ScoredArtist, ...]:
    scores: dict[str, float] = {}
    for seed in seeds:
        scores[seed.artist_key] = scores.get(seed.artist_key, 0.0) + float(seed.weight)
    return _ordered(scores)
