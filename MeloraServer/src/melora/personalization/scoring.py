"""Puntuación pura de artistas de la regla común de los mixes (M23b S6a, spec m23b-generation §3.2).

Sin base, sin red y sin reloj. Los similares llegan como `artist_key -> {similar_key: match}`.

Regla (D-307.1):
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

from melora.personalization.profile import Seed

MATCH_FLOOR = 0.25

SimilarGraph = Mapping[str, Mapping[str, float]]


@dataclass(frozen=True, slots=True)
class ScoredArtist:
    artist_key: str
    score: float


def _ordered(scores: Mapping[str, float]) -> tuple[ScoredArtist, ...]:
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return tuple(ScoredArtist(artist_key=key, score=score) for key, score in ranked)


def _is_valid_match(match: float) -> bool:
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
            if candidate in excluded or not _is_valid_match(match) or match < match_floor:
                continue
            scores[candidate] = scores.get(candidate, 0.0) + match * seed.weight
    return _ordered(scores)


def score_own_artists(seeds: Sequence[Seed]) -> tuple[ScoredArtist, ...]:
    scores: dict[str, float] = {}
    for seed in seeds:
        scores[seed.artist_key] = scores.get(seed.artist_key, 0.0) + float(seed.weight)
    return _ordered(scores)
