"""Agrupación pura de las semillas de los Daily (M23b S5, spec m23b-generation §3.3).

Sin base, sin red y sin reloj. Los similares llegan como `artist_key -> {similar_key: match}`.

Regla (D-303.6, D-309):
- `afinidad(a, b) = max(match(a->b), match(b->a), jaccard(similares(a)+a, similares(b)+b))`.
- Voraz con enlace medio: las semillas con >= `MIN_SIMILARS_TO_GROUP` similares, de mayor a menor peso
  (empate por clave), se unen al grupo de mayor afinidad media si esa media >= `affinity_threshold`;
  si no, abren un grupo.
- Un grupo es claro con >= `min_seeds` semillas (2, D-309) y >= `min_share` del peso total.
- Las semillas que no están en un grupo claro (no claros, sin similares o fuera del tope) se reparten por
  mayor afinidad media; si no hay ningún grupo claro, todas van a un único grupo.
- Los grupos claros se ordenan por peso sumado y se quedan los `max_groups` primeros.

El método es solución propia: Spotify no publica el suyo y Last.fm no da grupos.
`slot` empieza en 1 y es el orden del grupo hoy, no una identidad.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from melora.personalization.profile import Seed
from melora.personalization.scoring import is_valid_match

DAILY_GROUP_AFFINITY = 0.25
DAILY_GROUP_MIN_SEEDS = 2
DAILY_GROUP_MIN_SHARE = 0.10
DAILY_MIX_MAX = 6
MIN_SIMILARS_TO_GROUP = 5

SimilarGraph = Mapping[str, Mapping[str, float]]


@dataclass(frozen=True, slots=True)
class DailyGroup:
    slot: int
    seed_keys: tuple[str, ...]
    weight: int


def affinity(a: str, b: str, similar: SimilarGraph) -> float:
    similar_a = similar.get(a, {})
    similar_b = similar.get(b, {})
    left = set(similar_a) | {a}
    right = set(similar_b) | {b}
    jaccard = len(left & right) / len(left | right)
    # R1-8: un `match` no finito o fuera de 0..1 no cuenta, igual que en `scoring` y `because`.
    match_ab = similar_a.get(b, 0.0)
    match_ba = similar_b.get(a, 0.0)
    return max(
        match_ab if is_valid_match(match_ab) else 0.0,
        match_ba if is_valid_match(match_ba) else 0.0,
        jaccard,
    )


def _mean_affinity(key: str, members: Sequence[str], similar: SimilarGraph) -> float:
    return sum(affinity(key, member, similar) for member in members) / len(members)


def _best_group(key: str, groups: Sequence[Sequence[str]], similar: SimilarGraph) -> tuple[float, int]:
    """(afinidad media, índice) del mejor grupo; en un empate, el primero."""
    scored = [(_mean_affinity(key, group, similar), -index) for index, group in enumerate(groups)]
    mean, negative_index = max(scored)
    return mean, -negative_index


def group_seeds(
    seeds: Sequence[Seed],
    similar: SimilarGraph,
    *,
    affinity_threshold: float = DAILY_GROUP_AFFINITY,
    min_seeds: int = DAILY_GROUP_MIN_SEEDS,
    min_share: float = DAILY_GROUP_MIN_SHARE,
    max_groups: int = DAILY_MIX_MAX,
) -> tuple[DailyGroup, ...]:
    if not seeds:
        return ()
    weight_of = {seed.artist_key: seed.weight for seed in seeds}
    total_weight = sum(weight_of.values())

    eligible = sorted(
        (seed for seed in seeds if len(similar.get(seed.artist_key, {})) >= MIN_SIMILARS_TO_GROUP),
        key=lambda seed: (-seed.weight, seed.artist_key),
    )
    groups: list[list[str]] = []
    for seed in eligible:
        if groups:
            mean, index = _best_group(seed.artist_key, groups, similar)
            if mean >= affinity_threshold:
                groups[index].append(seed.artist_key)
                continue
        groups.append([seed.artist_key])

    def group_weight(group: Sequence[str]) -> int:
        return sum(weight_of[key] for key in group)

    clear = [
        group
        for group in groups
        if len(group) >= min_seeds and total_weight > 0 and group_weight(group) >= min_share * total_weight
    ]
    clear.sort(key=lambda group: (-group_weight(group), group[0]))
    kept = [list(group) for group in clear[:max_groups]]

    placed = {key for group in kept for key in group}
    leftovers = [seed.artist_key for seed in seeds if seed.artist_key not in placed]
    if not kept:
        kept = [[seed.artist_key for seed in seeds]]
    else:
        for key in leftovers:
            _, index = _best_group(key, kept, similar)
            kept[index].append(key)

    return tuple(
        DailyGroup(slot=slot, seed_keys=tuple(group), weight=group_weight(group))
        for slot, group in enumerate(kept, start=1)
    )
