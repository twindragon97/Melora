"""Tabla de casos de la readiness (M23a S9, spec m23a-signals §7, DM-2, DM-3, DM-8, DM-11)."""

from __future__ import annotations

import ast
from dataclasses import replace
from itertools import product
from pathlib import Path

import pytest

from melora.lastfm.readiness_policy import (
    INSUFFICIENT,
    READY,
    WARMING,
    ArtistCounts,
    ReadinessConfig,
    ReadinessInputs,
    artist_weight,
    evaluate_readiness,
    publish,
)

MIGRATION = Path(__file__).parents[2] / "src/melora/migrations/versions/0047_mix_generation.py"


def _strong(**overrides) -> ReadinessInputs:
    """Perfil que lo cumple todo: cobertura 100."""
    base = ReadinessInputs(
        is_linked=True,
        has_lastfm_signal=True,
        use_listening_history=True,
        artists=[ArtistCounts(lastfm_overall_playcount=10)] * 15,
        explicit_items=10,
        lastfm_recent_total=20,
        local_listens_30d=0,
        seeds_with_enough_similars=6,
        seeds_with_enough_tags=5,
        distinct_seed_artists=10,
    )
    return replace(base, **overrides)


def _dimension(result, name):
    return next(d for d in result.dimensions if d.name == name)


# --- publicación: DM-22 (retira DM-2 y DM-3) -------------------------------------------------------------------


def test_ready_engine_is_published_as_warming_initial_generation_pending():
    result = evaluate_readiness(_strong())
    assert (result.engine_state, result.published_state, result.reason_code) == (
        READY,
        WARMING,
        "initial_generation_pending",
    )
    assert result.coverage == 100


@pytest.mark.parametrize(
    ("engine_state", "has_mix", "expected"),
    [
        (INSUFFICIENT, False, (INSUFFICIENT, "insufficient_signals")),
        (INSUFFICIENT, True, (INSUFFICIENT, "insufficient_signals")),
        (WARMING, False, (WARMING, "warming")),
        (WARMING, True, (WARMING, "warming")),
        (READY, False, (WARMING, "initial_generation_pending")),
        (READY, True, (READY, "ready")),
    ],
)
def test_publish_table_dm22(engine_state, has_mix, expected):
    assert publish(engine_state, has_mix) == expected


def test_ready_is_never_published_without_a_published_mix_for_any_input_grid():
    for linked, signal, history, previous in product((True, False), (True, False), (True, False), (None, INSUFFICIENT, WARMING, READY)):
        result = evaluate_readiness(
            _strong(is_linked=linked, has_lastfm_signal=signal, use_listening_history=history, previous_engine_state=previous)
        )
        assert result.published_state != READY


def test_ready_is_published_only_when_linked_engine_ready_and_mix_published():
    result = evaluate_readiness(_strong(has_published_mix=True))
    assert (result.engine_state, result.published_state, result.reason_code) == (READY, READY, "ready")
    unlinked = evaluate_readiness(_strong(is_linked=False, has_published_mix=True))
    assert (unlinked.published_state, unlinked.reason_code) == (INSUFFICIENT, "not_linked")


def test_not_linked_is_insufficient_not_linked():
    result = evaluate_readiness(_strong(is_linked=False))
    assert (result.engine_state, result.published_state, result.reason_code) == (
        INSUFFICIENT,
        INSUFFICIENT,
        "not_linked",
    )


def test_published_reason_codes_exist_in_migration_tuple():
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    reasons: tuple[str, ...] = ()
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "_PERSONALIZATION_REASONS":
            reasons = ast.literal_eval(node.value)
    produced = {publish(state, has_mix)[1] for state in (INSUFFICIENT, WARMING, READY) for has_mix in (False, True)}
    produced |= {"not_linked"}
    assert produced <= set(reasons)


# --- DM-11, D-14 -------------------------------------------------------------------------------


def test_without_a_lastfm_signal_it_is_insufficient_even_with_lots_of_local_data():
    local = ArtistCounts(local_listens=500, explicit_count=5, is_followed=True)
    result = evaluate_readiness(
        _strong(has_lastfm_signal=False, artists=[local] * 30, local_listens_30d=500, explicit_items=100)
    )
    assert result.coverage == 100
    assert result.engine_state == INSUFFICIENT
    assert "lastfm_signal" in result.failed_prerequisites
    assert result.reason_code == "insufficient_signals"


# --- DM-8: max, no suma ------------------------------------------------------------------------


def test_artist_weight_is_max_of_sources_plus_explicit_plus_follow():
    artist = ArtistCounts(
        lastfm_overall_playcount=10,
        lastfm_month_playcount=4,
        lastfm_recent_plays_30d=2,
        local_listens=7,
        explicit_count=2,
        is_followed=True,
    )
    assert artist_weight(artist, use_listening_history=True) == 10 + 2 + 3


def test_same_listens_on_both_sides_are_not_counted_twice():
    both = ArtistCounts(lastfm_overall_playcount=8, local_listens=8)
    lastfm_only = ArtistCounts(lastfm_overall_playcount=8)
    assert artist_weight(both, True) == artist_weight(lastfm_only, True) == 8


def test_local_ahead_of_lastfm_wins_instead_of_adding():
    assert artist_weight(ArtistCounts(lastfm_overall_playcount=3, local_listens=9), True) == 9


# --- D-304.2: el interruptor ------------------------------------------------------------------


def test_history_switch_off_ignores_only_listens_and_keeps_likes_and_follows():
    artist = ArtistCounts(local_listens=50, explicit_count=2, is_followed=True)
    assert artist_weight(artist, use_listening_history=False) == 2 + 3
    assert artist_weight(artist, use_listening_history=True) == 50 + 2 + 3


def test_history_switch_off_drops_local_recency_but_not_lastfm_recency():
    inputs = _strong(lastfm_recent_total=0, local_listens_30d=20)
    assert _dimension(evaluate_readiness(inputs), "temporal_recency").observed == 20
    off = evaluate_readiness(replace(inputs, use_listening_history=False))
    assert _dimension(off, "temporal_recency").observed == 0
    lastfm = evaluate_readiness(replace(inputs, use_listening_history=False, lastfm_recent_total=12))
    assert _dimension(lastfm, "temporal_recency").observed == 12


def test_switch_does_not_mutate_inputs():
    artists = [ArtistCounts(local_listens=9)]
    inputs = _strong(artists=artists, use_listening_history=False)
    evaluate_readiness(inputs)
    assert artists == [ArtistCounts(local_listens=9)]


def test_recency_takes_max_of_lastfm_and_local_not_sum():
    result = evaluate_readiness(_strong(lastfm_recent_total=15, local_listens_30d=15))
    assert _dimension(result, "temporal_recency").observed == 15


# --- dimensiones y bordes ----------------------------------------------------------------------


def test_breadth_floor_is_exactly_three_or_follow_or_one_explicit():
    artists = [
        ArtistCounts(lastfm_overall_playcount=3),  # cuenta
        ArtistCounts(lastfm_overall_playcount=2),  # no
        ArtistCounts(lastfm_overall_playcount=1, is_followed=True),  # cuenta
        ArtistCounts(explicit_count=1),  # cuenta
    ]
    assert _dimension(evaluate_readiness(_strong(artists=artists)), "artist_breadth").observed == 3


def test_affinity_depth_sums_five_largest_weights_only():
    artists = [ArtistCounts(lastfm_overall_playcount=n) for n in (9, 8, 7, 6, 5, 4, 3)]
    assert _dimension(evaluate_readiness(_strong(artists=artists)), "affinity_depth").observed == 35


def test_dimension_saturates_at_one():
    result = evaluate_readiness(_strong(explicit_items=1000))
    assert _dimension(result, "explicit_preference").score == 1.0


def test_hard_prerequisite_edges_expandability_seeds_and_positive_dimensions():
    config = ReadinessConfig()
    ok = evaluate_readiness(_strong(seeds_with_enough_similars=3))
    assert "expandability_fraction" not in ok.failed_prerequisites
    low = evaluate_readiness(_strong(seeds_with_enough_similars=2))
    assert "expandability_fraction" in low.failed_prerequisites and low.engine_state == INSUFFICIENT
    assert "distinct_seed_artists" not in evaluate_readiness(_strong(distinct_seed_artists=5)).failed_prerequisites
    assert "distinct_seed_artists" in evaluate_readiness(_strong(distinct_seed_artists=4)).failed_prerequisites
    three = _strong(
        artists=[ArtistCounts(lastfm_overall_playcount=3)], explicit_items=0, lastfm_recent_total=0, seeds_with_enough_tags=0
    )
    four = replace(three, lastfm_recent_total=1)
    assert "positive_dimensions" in evaluate_readiness(three).failed_prerequisites
    assert "positive_dimensions" not in evaluate_readiness(four).failed_prerequisites
    assert config.min_positive_dimensions == 4


def test_exact_coverage_thresholds_promote_and_one_below_does_not():
    inputs = _strong(seeds_with_enough_tags=0)  # cobertura 90
    coverage = evaluate_readiness(inputs).coverage
    at = evaluate_readiness(inputs, ReadinessConfig(ready_threshold=coverage))
    below = evaluate_readiness(inputs, ReadinessConfig(ready_threshold=coverage + 0.001, warming_threshold=coverage))
    under = evaluate_readiness(inputs, ReadinessConfig(ready_threshold=coverage + 1, warming_threshold=coverage + 0.001))
    assert (at.engine_state, below.engine_state, under.engine_state) == (READY, WARMING, INSUFFICIENT)


# --- histéresis ---------------------------------------------------------------------------------


def test_promotion_is_immediate():
    result = evaluate_readiness(_strong(previous_engine_state=WARMING))
    assert result.engine_state == READY and result.below_threshold_evals == 0


def test_inside_the_five_point_band_the_state_is_held_and_nothing_is_counted():
    inputs = _strong(previous_engine_state=READY)
    coverage = evaluate_readiness(inputs).coverage
    result = evaluate_readiness(inputs, ReadinessConfig(ready_threshold=coverage + 5))
    assert result.engine_state == READY and result.below_threshold_evals == 0


def test_demotion_needs_two_consecutive_evals_below_threshold_minus_hysteresis():
    inputs = _strong(previous_engine_state=READY)
    coverage = evaluate_readiness(inputs).coverage
    config = ReadinessConfig(ready_threshold=coverage + 5.001)
    first = evaluate_readiness(inputs, config)
    assert (first.engine_state, first.below_threshold_evals) == (READY, 1)
    second = evaluate_readiness(replace(inputs, previous_below_threshold_evals=1), config)
    assert (second.engine_state, second.below_threshold_evals) == (WARMING, 0)
    assert second.published_state == WARMING and second.reason_code == "warming"


def test_a_recovery_between_the_two_evals_resets_the_count():
    inputs = _strong(previous_engine_state=READY, previous_below_threshold_evals=1)
    recovered = evaluate_readiness(inputs)  # umbrales por defecto: cobertura 100
    assert (recovered.engine_state, recovered.below_threshold_evals) == (READY, 0)


def test_failing_a_prerequisite_also_waits_two_evals_to_demote():
    inputs = _strong(previous_engine_state=READY, has_lastfm_signal=False)
    first = evaluate_readiness(inputs)
    assert (first.engine_state, first.below_threshold_evals) == (READY, 1)
    second = evaluate_readiness(replace(inputs, previous_below_threshold_evals=1))
    assert (second.engine_state, second.below_threshold_evals) == (INSUFFICIENT, 0)


def test_first_evaluation_takes_the_raw_state():
    assert evaluate_readiness(_strong(has_lastfm_signal=False)).engine_state == INSUFFICIENT


# --- la cuenta del owner (a ojo; S0 R6) --------------------------------------------------------


def _owner_account(**overrides) -> ReadinessInputs:
    """21 artistas, 487 escuchas, 61 loved, 4 artistas a 7 días. Lo no medido va en los parámetros."""
    artists = [ArtistCounts(lastfm_overall_playcount=n) for n in [60, 50, 40, 35, 30, 25, 20, 18, 16, 14, 12, 10, 8, 6, 5, 4, 3, 2, 2, 1, 1]]
    base = _strong(
        artists=artists,
        explicit_items=61,
        lastfm_recent_total=16,
        seeds_with_enough_similars=0,
        seeds_with_enough_tags=0,
        distinct_seed_artists=0,
    )
    return replace(base, **overrides)


def test_owner_account_before_the_graph_is_probed_is_stopped_by_expandability():
    result = evaluate_readiness(_owner_account())
    assert result.engine_state == INSUFFICIENT
    assert "expandability_fraction" in result.failed_prerequisites


def test_owner_account_with_a_healthy_graph_would_reach_the_engine_ready():
    result = evaluate_readiness(_owner_account(seeds_with_enough_similars=8, seeds_with_enough_tags=6, distinct_seed_artists=10))
    assert result.engine_state == READY
    assert result.published_state == WARMING
