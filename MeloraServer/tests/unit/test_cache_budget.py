"""Parte pura del presupuesto de cachés de Last.fm (M23b S16, D-64)."""

from __future__ import annotations

from melora.lastfm import cache_budget as b


def sizes(**overrides: int) -> dict[str, int]:
    base = {name: 0 for name in b.CATEGORY_OF_SOURCE}
    base.update(overrides)
    return base


def test_under_the_threshold_nothing_is_evicted() -> None:
    assert b.plan_eviction(sizes(tag_cache=50, artist_cache=50), threshold_bytes=100) == ()


def test_charts_go_first_then_graph_then_durations_then_memory() -> None:
    plan = b.plan_eviction(
        sizes(tag_cache=10, artist_cache=10, track_duration=10, candidate_memory=10), threshold_bytes=0
    )
    assert [step.source for step in plan] == [
        b.SOURCE_TAG_CACHE,
        b.SOURCE_ARTIST_CACHE,
        b.SOURCE_TRACK_DURATION,
        b.SOURCE_CANDIDATE_MEMORY,
    ]


def test_it_stops_as_soon_as_the_total_is_under_the_threshold() -> None:
    plan = b.plan_eviction(sizes(tag_cache=30, artist_cache=30, track_duration=30), threshold_bytes=75)
    assert plan == (b.EvictionStep(b.SOURCE_TAG_CACHE, 15),)
    plan = b.plan_eviction(sizes(tag_cache=30, artist_cache=30, track_duration=30), threshold_bytes=50)
    assert plan == (b.EvictionStep(b.SOURCE_TAG_CACHE, 30), b.EvictionStep(b.SOURCE_ARTIST_CACHE, 10))


def test_private_signals_count_towards_the_total_but_are_never_evicted() -> None:
    plan = b.plan_eviction(sizes(loved_signals=500, other_signals=500, recommendation_sets=500, tag_cache=20), 0)
    assert plan == (b.EvictionStep(b.SOURCE_TAG_CACHE, 20),)
    private = {b.SOURCE_LOVED_SIGNALS, b.SOURCE_OTHER_SIGNALS, b.SOURCE_RECOMMENDATION_SETS}
    assert private.isdisjoint(b.EVICTION_ORDER)


def test_private_weight_makes_the_shared_caches_pay() -> None:
    plan = b.plan_eviction(sizes(loved_signals=90, tag_cache=20), threshold_bytes=100)
    assert plan == (b.EvictionStep(b.SOURCE_TAG_CACHE, 10),)


def test_category_totals_always_have_the_four_categories() -> None:
    totals = b.category_totals(sizes(other_signals=3, recommendation_sets=4, track_duration=5, tag_cache=6))
    assert totals == {"loved": 0, "profile": 7, "graph": 5, "charts": 6}


def test_quota_freezes_only_graph_and_charts() -> None:
    assert b.is_over_quota("graph", 100, 100) and b.is_over_quota("charts", 101, 100)
    assert not b.is_over_quota("graph", 99, 100)
    assert not b.is_over_quota("loved", 10**9, 100) and not b.is_over_quota("profile", 10**9, 100)
