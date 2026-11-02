import pytest

from melora.personalization.profile import Seed
from melora.personalization.scoring import MATCH_FLOOR, score_own_artists, score_similar_artists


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
