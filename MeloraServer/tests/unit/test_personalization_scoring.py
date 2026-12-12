import pytest

from melora.personalization.profile import Seed
from melora.personalization.scoring import (
    MATCH_FLOOR,
    MATCH_FLOORS,
    ProviderSimilar,
    provider_similar,
    rank_similar_artists,
    ranked_neighbours,
    score_own_artists,
    score_similar_artists,
    score_similar_by_provider,
)


def seed(key: str, weight: int, can_expand: bool = True) -> Seed:
    return Seed(artist_key=key, name=key, weight=weight, can_expand=can_expand)


def as_pairs(scored):
    return [(item.artist_key, item.score) for item in scored]


def test_match_floor_default() -> None:
    assert MATCH_FLOOR == 0.25


@pytest.mark.parametrize(
    ("name", "seeds", "similar", "excluded", "expected"),
    [
        (
            "suma ponderada sobre varias semillas",
            [seed("s1", 10), seed("s2", 4)],
            {"s1": {"x": 0.5, "y": 0.5}, "s2": {"x": 0.5}},
            frozenset(),
            [("x", 7.0), ("y", 5.0)],
        ),
        (
            "0,24 fuera",
            [seed("s1", 10)],
            {"s1": {"x": 0.24}},
            frozenset(),
            [],
        ),
        (
            "0,25 dentro",
            [seed("s1", 10)],
            {"s1": {"x": 0.25}},
            frozenset(),
            [("x", 2.5)],
        ),
        (
            "bajo el suelo en una semilla y sobre él en otra: solo suma la de encima",
            [seed("s1", 10), seed("s2", 2)],
            {"s1": {"x": 0.1}, "s2": {"x": 0.5}},
            frozenset(),
            [("x", 1.0)],
        ),
        (
            "los excluidos no salen",
            [seed("s1", 10)],
            {"s1": {"x": 0.9, "y": 0.8}},
            frozenset({"x"}),
            [("y", 8.0)],
        ),
        (
            "una semilla que no expande no aporta",
            [seed("s1", 10, can_expand=False), seed("s2", 1)],
            {"s1": {"x": 1.0}, "s2": {"y": 1.0}},
            frozenset(),
            [("y", 1.0)],
        ),
        (
            "empate por clave",
            [seed("s1", 10)],
            {"s1": {"b": 0.5, "a": 0.5, "c": 0.6}},
            frozenset(),
            [("c", 6.0), ("a", 5.0), ("b", 5.0)],
        ),
        (
            "match no finito o fuera de 0..1 se ignora",
            [seed("s1", 10)],
            {"s1": {"nan": float("nan"), "inf": float("inf"), "big": 1.5, "neg": -0.5, "ok": 0.5}},
            frozenset(),
            [("ok", 5.0)],
        ),
        (
            "una semilla puede ser similar de otra",
            [seed("s1", 10), seed("s2", 5)],
            {"s1": {"s2": 0.5}},
            frozenset(),
            [("s2", 5.0)],
        ),
    ],
)
def test_score_similar_artists(name, seeds, similar, excluded, expected) -> None:
    assert as_pairs(score_similar_artists(seeds, similar, excluded=excluded)) == expected, name


def test_custom_match_floor() -> None:
    result = score_similar_artists([seed("s1", 10)], {"s1": {"x": 0.4}}, match_floor=0.5)
    assert result == ()


def test_own_artists_by_weight_then_key() -> None:
    result = score_own_artists([seed("b", 5), seed("a", 5), seed("c", 9), seed("d", 1, can_expand=False)])
    assert as_pairs(result) == [("c", 9.0), ("a", 5.0), ("b", 5.0), ("d", 1.0)]


def test_own_artists_empty() -> None:
    assert score_own_artists([]) == ()


GRAPH_A = {"s": {"a1": 0.30, "a2": 0.26}}
GRAPH_B = {"s": {"b1": 0.95, "a2": 0.90}}


def test_match_floors_per_provider() -> None:
    assert MATCH_FLOORS == {"lastfm": 0.25, "listenbrainz": 0.5}
    assert MATCH_FLOOR == MATCH_FLOORS["lastfm"]


def test_rank_interleaves_without_summing_or_sorting_by_score() -> None:
    similar = ProviderSimilar(by_provider={"lastfm": GRAPH_A, "listenbrainz": GRAPH_B})
    result = rank_similar_artists([seed("s", 1)], similar)
    assert [item.artist_key for item in result] == ["a1", "b1", "a2"]


def test_rank_ignores_insertion_order_of_providers() -> None:
    similar = ProviderSimilar(by_provider={"listenbrainz": GRAPH_B, "lastfm": GRAPH_A})
    assert [name for name, _ in similar.graphs()] == ["lastfm", "listenbrainz"]
    result = rank_similar_artists([seed("s", 1)], similar)
    assert [item.artist_key for item in result] == ["a1", "b1", "a2"]


def test_repeated_artist_appears_once_in_first_position() -> None:
    similar = ProviderSimilar(by_provider={"lastfm": {"s": {"x": 0.9, "y": 0.8}}, "listenbrainz": {"s": {"x": 0.9}}})
    result = rank_similar_artists([seed("s", 1)], similar)
    assert [item.artist_key for item in result] == ["x", "y"]


def test_floor_is_per_provider() -> None:
    similar = ProviderSimilar(
        by_provider={"lastfm": {"s": {"y": 0.30}}, "listenbrainz": {"s": {"x": 0.40}}}
    )
    by_provider = dict(score_similar_by_provider([seed("s", 1)], similar))
    assert [item.artist_key for item in by_provider["lastfm"]] == ["y"]
    assert by_provider["listenbrainz"] == ()


def test_flat_dict_is_the_lastfm_graph() -> None:
    assert provider_similar(GRAPH_A) == ProviderSimilar(by_provider={"lastfm": GRAPH_A})
    flat = rank_similar_artists([seed("s", 1)], GRAPH_A)
    assert flat == rank_similar_artists([seed("s", 1)], ProviderSimilar({"lastfm": GRAPH_A}))
    assert as_pairs(flat) == as_pairs(score_similar_artists([seed("s", 1)], GRAPH_A))


def test_provider_similar_returns_existing_instance() -> None:
    similar = ProviderSimilar(by_provider={"lastfm": GRAPH_A})
    assert provider_similar(similar) is similar


def test_unknown_provider_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown graph provider"):
        ProviderSimilar(by_provider={"spotify": GRAPH_A})


def test_provider_without_floor_fails_closed() -> None:
    similar = ProviderSimilar(by_provider={"listenbrainz": GRAPH_B})
    with pytest.raises(KeyError, match="listenbrainz"):
        rank_similar_artists([seed("s", 1)], similar, match_floors={"lastfm": 0.25})


def test_neighbours_union_and_provider_filter() -> None:
    similar = ProviderSimilar(by_provider={"lastfm": GRAPH_A, "listenbrainz": GRAPH_B})
    assert similar.neighbours("s") == {"a1", "a2", "b1"}
    assert similar.neighbours("s", "listenbrainz") == {"b1", "a2"}
    assert similar.neighbours("other") == frozenset()


def test_ranked_neighbours_without_floors_keeps_everything() -> None:
    similar = ProviderSimilar(by_provider={"lastfm": {"s": {"a": 0.1, "b": 0.2}}, "listenbrainz": {"s": {"c": 0.3}}})
    assert ranked_neighbours(similar, "s") == ("b", "c", "a")


def test_ranked_neighbours_with_floors_filters_per_provider() -> None:
    similar = ProviderSimilar(
        by_provider={"lastfm": {"s": {"a": 0.1, "b": 0.3}}, "listenbrainz": {"s": {"c": 0.4, "d": 0.6}}}
    )
    assert ranked_neighbours(similar, "s", match_floors=MATCH_FLOORS) == ("b", "d")


def test_ranked_neighbours_ties_break_by_key() -> None:
    assert ranked_neighbours({"s": {"b": 0.5, "a": 0.5}}, "s") == ("a", "b")
