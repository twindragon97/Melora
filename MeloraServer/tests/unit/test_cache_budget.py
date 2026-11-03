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


def test_private_weight_does_not_count_for_the_eviction_threshold() -> None:
    # R3-M2: lo privado no se puede desalojar; contarlo vaciaría la caché compartida en cada pasada.
    assert b.plan_eviction(sizes(loved_signals=90, tag_cache=20), threshold_bytes=100) == ()
    assert b.plan_eviction(sizes(loved_signals=900, other_signals=900, tag_cache=30), threshold_bytes=25) == (
        b.EvictionStep(b.SOURCE_TAG_CACHE, 5),
    )
    assert b.private_bytes(sizes(loved_signals=1, other_signals=2, recommendation_sets=4, tag_cache=8)) == 7
    assert b.evictable_bytes(sizes(loved_signals=1, tag_cache=8, track_duration=16)) == 24


def test_category_totals_always_have_the_four_categories() -> None:
    totals = b.category_totals(sizes(other_signals=3, recommendation_sets=4, track_duration=5, tag_cache=6))
    assert totals == {"loved": 0, "profile": 7, "graph": 5, "charts": 6}


def totals(**overrides: int) -> dict[str, int]:
    return {"loved": 0, "profile": 0, "graph": 0, "charts": 0, **overrides}


def test_the_category_quotas_are_the_adr_ones() -> None:
    assert b.GRAPH_QUOTA_BYTES == 20 * b.MEGABYTE and b.CHARTS_QUOTA_BYTES == 5 * b.MEGABYTE


def test_global_quota_freezes_only_graph_and_charts() -> None:
    usage = totals(loved=100)
    assert b.is_over_quota("graph", usage, 100) and b.is_over_quota("charts", usage, 100)
    assert not b.is_over_quota("graph", totals(loved=99), 100)
    huge = totals(loved=10**9, profile=10**9)
    assert not b.is_over_quota("loved", huge, 100) and not b.is_over_quota("profile", huge, 100)


def test_charts_over_its_quota_freeze_with_the_total_under_the_cap() -> None:
    usage = totals(charts=b.CHARTS_QUOTA_BYTES)
    assert sum(usage.values()) < b.QUOTA_BYTES
    assert b.is_over_quota("charts", usage)


def test_graph_under_its_quota_is_not_frozen_even_if_charts_are() -> None:
    usage = totals(graph=b.GRAPH_QUOTA_BYTES - 1, charts=b.CHARTS_QUOTA_BYTES + 1)
    assert b.is_over_quota("charts", usage)
    assert not b.is_over_quota("graph", usage)
    assert b.is_over_quota("graph", totals(graph=b.GRAPH_QUOTA_BYTES))


QUOTAS = {"graph": 100, "charts": 50}


def test_quota_eviction_ignores_categories_under_their_quota() -> None:
    assert b.plan_quota_eviction(sizes(artist_cache=99, tag_cache=49), QUOTAS) == ()


def test_quota_eviction_brings_the_category_down_to_the_target_in_graph_order() -> None:
    plan = b.plan_quota_eviction(sizes(artist_cache=60, track_duration=30, candidate_memory=20), QUOTAS)
    # 110 -> 90 (el 90 % de 100): 20 bytes, del artista primero.
    assert plan == (b.EvictionStep("artist_cache", 20),)
    plan = b.plan_quota_eviction(sizes(artist_cache=10, track_duration=30, candidate_memory=70), QUOTAS)
    assert plan == (b.EvictionStep("artist_cache", 10), b.EvictionStep("track_duration", 10))


def test_quota_eviction_never_touches_private_sources_or_the_other_category() -> None:
    plan = b.plan_quota_eviction(sizes(loved_signals=999, other_signals=999, artist_cache=100, tag_cache=10), QUOTAS)
    assert [step.source for step in plan] == ["artist_cache"]
