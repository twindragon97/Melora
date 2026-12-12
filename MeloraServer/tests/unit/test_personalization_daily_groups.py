"""Agrupación pura de los Daily."""

from __future__ import annotations

import pytest

from melora.personalization.daily_groups import DailyGroup, affinity, group_seeds, grouping_provider
from melora.personalization.graph_provider_access import LASTFM, LISTENBRAINZ
from melora.personalization.profile import Seed
from melora.personalization.scoring import ProviderSimilar


def _seed(key: str, weight: int) -> Seed:
    return Seed(artist_key=key, name=key, weight=weight, can_expand=True)


def _style(prefix: str, members: list[str], graph: dict[str, dict[str, float]], size: int = 6) -> None:
    """Los miembros comparten los mismos `size` similares: jaccard alto entre ellos, 0 con otro estilo."""
    shared = {f"{prefix}-s{index}": 0.5 for index in range(size)}
    for member in members:
        graph[member] = dict(shared)


def test_no_seeds_gives_no_groups() -> None:
    assert group_seeds([], {}) == ()


def test_one_seed_gives_one_group_even_without_similars() -> None:
    assert group_seeds([_seed("a", 10)], {}) == (DailyGroup(slot=1, seed_keys=("a",), weight=10),)


def test_two_clearly_separated_styles_give_two_groups() -> None:
    graph: dict[str, dict[str, float]] = {}
    _style("rock", ["r1", "r2", "r3"], graph)
    _style("jazz", ["j1", "j2"], graph)
    seeds = [_seed("r1", 50), _seed("r2", 40), _seed("r3", 30), _seed("j1", 25), _seed("j2", 20)]

    groups = group_seeds(seeds, graph)

    assert groups == (
        DailyGroup(slot=1, seed_keys=("r1", "r2", "r3"), weight=120),
        DailyGroup(slot=2, seed_keys=("j1", "j2"), weight=45),
    )


def test_a_one_seed_group_is_not_clear_and_is_distributed() -> None:
    graph: dict[str, dict[str, float]] = {}
    _style("rock", ["r1", "r2"], graph)
    _style("jazz", ["j1"], graph)
    seeds = [_seed("r1", 30), _seed("r2", 30), _seed("j1", 40)]

    groups = group_seeds(seeds, graph)

    assert len(groups) == 1
    assert set(groups[0].seed_keys) == {"r1", "r2", "j1"}


def test_seed_with_few_similars_goes_to_the_group_it_is_closest_to() -> None:
    graph: dict[str, dict[str, float]] = {}
    _style("rock", ["r1", "r2"], graph)
    _style("jazz", ["j1", "j2"], graph)
    # Menos de 5 similares: no agrupa por sí sola, pero comparte tres con jazz.
    graph["few"] = {"jazz-s0": 0.5, "jazz-s1": 0.5, "jazz-s2": 0.5}
    seeds = [_seed("r1", 50), _seed("r2", 40), _seed("j1", 30), _seed("j2", 20), _seed("few", 5)]

    groups = group_seeds(seeds, graph)

    assert [group.seed_keys for group in groups] == [("r1", "r2"), ("j1", "j2", "few")]


def test_seed_without_similars_or_affinity_goes_to_group_one() -> None:
    graph: dict[str, dict[str, float]] = {}
    _style("rock", ["r1", "r2"], graph)
    _style("jazz", ["j1", "j2"], graph)
    seeds = [_seed("r1", 50), _seed("r2", 40), _seed("j1", 30), _seed("j2", 20), _seed("lone", 5)]

    groups = group_seeds(seeds, graph)

    assert groups[0].seed_keys == ("r1", "r2", "lone")
    assert groups[1].seed_keys == ("j1", "j2")


def test_cap_of_six_groups_and_the_surplus_is_distributed() -> None:
    graph: dict[str, dict[str, float]] = {}
    seeds: list[Seed] = []
    for style in range(7):
        members = [f"s{style}a", f"s{style}b"]
        _style(f"style{style}", members, graph)
        seeds += [_seed(members[0], 70 - style), _seed(members[1], 69 - style)]

    groups = group_seeds(seeds, graph)

    assert len(groups) == 6
    assert [group.slot for group in groups] == [1, 2, 3, 4, 5, 6]
    placed = [key for group in groups for key in group.seed_keys]
    assert sorted(placed) == sorted(seed.artist_key for seed in seeds)
    # El séptimo estilo, el más ligero, no tiene afinidad con nadie y cae en el grupo 1.
    assert {"s6a", "s6b"} <= set(groups[0].seed_keys)


def test_groups_are_ordered_by_summed_weight() -> None:
    graph: dict[str, dict[str, float]] = {}
    _style("light", ["l1", "l2"], graph)
    _style("heavy", ["h1", "h2", "h3"], graph)
    # El mayor peso individual es del estilo ligero, pero el estilo pesado suma más.
    seeds = [_seed("l1", 60), _seed("l2", 10), _seed("h1", 40), _seed("h2", 40), _seed("h3", 40)]

    groups = group_seeds(seeds, graph)

    assert [group.seed_keys for group in groups] == [("h1", "h2", "h3"), ("l1", "l2")]
    assert [group.weight for group in groups] == [120, 70]


def test_ties_are_broken_by_key() -> None:
    graph: dict[str, dict[str, float]] = {}
    _style("x", ["b", "a"], graph)

    groups = group_seeds([_seed("b", 10), _seed("a", 10)], graph)

    assert groups[0].seed_keys == ("a", "b")


def test_affinity_uses_jaccard_when_there_is_no_direct_match() -> None:
    graph = {"a": {"s0": 0.1, "s1": 0.1, "s2": 0.1}, "b": {"s0": 0.1, "s1": 0.1, "s2": 0.1}}
    # {s0,s1,s2,a} y {s0,s1,s2,b}: 3 comunes de 5.
    assert affinity("a", "b", graph) == pytest.approx(3 / 5)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -0.5, 1.5])
def test_affinity_ignores_a_match_that_is_not_finite_or_outside_zero_to_one(bad: float) -> None:
    """Con un `match` NaN `max` dependía del orden de los argumentos."""
    graph = {"a": {"b": bad}, "b": {"a": bad}}
    # Sin match válido queda Jaccard: {a,b} frente a {b,a}.
    assert affinity("a", "b", graph) == affinity("b", "a", graph) == 1.0
    graph = {"a": {"b": bad, "s0": 0.1}, "b": {"s0": 0.1}}
    assert affinity("a", "b", graph) == affinity("b", "a", graph) == pytest.approx(2 / 3)


def test_affinity_takes_the_direct_match_in_either_direction_when_it_is_higher() -> None:
    graph = {"a": {"s0": 0.1}, "b": {"a": 0.9}}
    assert affinity("a", "b", graph) == 0.9
    assert affinity("b", "a", graph) == 0.9


def test_account_of_21_artists_shaped_like_the_owners_gives_two_groups() -> None:
    # Datos inventados: nombres y valores no son de la cuenta real; sólo su forma
    # (19 artistas de un estilo y 2 de otro bien diferenciado, con el segundo por encima del 10 % del peso).
    graph: dict[str, dict[str, float]] = {}
    main_style = [f"metal{index:02d}" for index in range(19)]
    other_style = ["folk-a", "folk-b"]
    _style("metal", main_style, graph, size=8)
    _style("folk", other_style, graph, size=8)
    seeds = [_seed(key, 50) for key in main_style] + [_seed(key, 60) for key in other_style]

    groups = group_seeds(seeds, graph)

    assert [len(group.seed_keys) for group in groups] == [19, 2]
    assert groups[0].weight == 950
    assert groups[1].seed_keys == ("folk-a", "folk-b")


def _edges(prefix: str, linked: dict[str, float]) -> dict[str, float]:
    """`linked` más vecinos propios hasta 5, para que la semilla sea elegible sin compartir nada con otra."""
    return {**linked, **{f"{prefix}-n{index}": 0.6 for index in range(5 - len(linked))}}


def test_two_seeds_joined_only_by_a_weak_listenbrainz_edge_are_not_grouped() -> None:
    listenbrainz = {
        "c": _edges("c", {"d": 0.9}),
        "d": _edges("d", {"c": 0.9}),
        "a": _edges("a", {"b": 0.3}),
        "b": _edges("b", {"a": 0.3}),
    }
    seeds = [_seed("c", 40), _seed("d", 30), _seed("a", 20), _seed("b", 10)]

    groups = group_seeds(seeds, ProviderSimilar(by_provider={LISTENBRAINZ: listenbrainz}))

    assert groups == (DailyGroup(slot=1, seed_keys=("c", "d", "a", "b"), weight=100),)


def test_the_same_edge_does_group_with_lastfm_scale() -> None:
    lastfm = {
        "c": _edges("c", {"d": 0.9}),
        "d": _edges("d", {"c": 0.9}),
        "a": _edges("a", {"b": 0.3}),
        "b": _edges("b", {"a": 0.3}),
    }
    seeds = [_seed("c", 40), _seed("d", 30), _seed("a", 20), _seed("b", 10)]

    groups = group_seeds(seeds, lastfm)

    assert [group.seed_keys for group in groups] == [("c", "d"), ("a", "b")]


def _eligible(prefix: str) -> dict[str, float]:
    return {f"{prefix}-n{index}": 0.6 for index in range(5)}


def test_lastfm_wins_when_it_has_enough_eligible_seeds_even_if_listenbrainz_has_more() -> None:
    similar = ProviderSimilar(
        by_provider={
            LASTFM: {"p": _eligible("p"), "q": _eligible("q")},
            LISTENBRAINZ: {"p": _eligible("p"), "q": _eligible("q"), "r": _eligible("r")},
        }
    )
    seeds = [_seed("p", 3), _seed("q", 2), _seed("r", 1)]

    assert grouping_provider(seeds, similar) == LASTFM


def test_listenbrainz_is_used_when_lastfm_has_too_few_eligible_seeds() -> None:
    similar = ProviderSimilar(
        by_provider={
            LASTFM: {"p": _eligible("p")},
            LISTENBRAINZ: {"p": _eligible("p"), "q": _eligible("q")},
        }
    )

    assert grouping_provider([_seed("p", 3), _seed("q", 2)], similar) == LISTENBRAINZ


def test_fallback_is_the_first_provider_with_any_seed_with_neighbours() -> None:
    similar = ProviderSimilar(by_provider={LASTFM: {}, LISTENBRAINZ: {"p": {"x": 0.9}}})

    assert grouping_provider([_seed("p", 3), _seed("q", 2)], similar) == LISTENBRAINZ


def test_without_any_graph_there_is_no_provider_and_one_group() -> None:
    seeds = [_seed("p", 3), _seed("q", 2)]

    assert grouping_provider(seeds, {}) is None
    assert grouping_provider(seeds, ProviderSimilar(by_provider={})) is None
    assert group_seeds(seeds, ProviderSimilar(by_provider={})) == (
        DailyGroup(slot=1, seed_keys=("p", "q"), weight=5),
    )
