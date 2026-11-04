from datetime import timedelta

import pytest

from melora.personalization.ytm_budget import BREAKER_BASE, BREAKER_MAX, breaker_delay
from melora.personalization.ytm_budget_store import (
    LOVED_BULK_RESOLUTION_MIN_SHARE,
    YTM_BACKGROUND_RESOLUTIONS_PER_HOUR,
    PostgresYtmBudgetStore,
    ResolutionClass,
    _RESERVE,
    split_resolutions_per_hour,
)


def test_streak_zero_is_five_minutes() -> None:
    assert breaker_delay(0, 0.0) == timedelta(minutes=5)


def test_delay_doubles_with_each_streak() -> None:
    assert [breaker_delay(n, 0.0) for n in range(4)] == [
        timedelta(minutes=5),
        timedelta(minutes=10),
        timedelta(minutes=20),
        timedelta(minutes=40),
    ]


def test_delay_is_capped_at_six_hours() -> None:
    assert breaker_delay(20, 0.0) == BREAKER_MAX
    assert breaker_delay(10_000, 0.0) == BREAKER_MAX


def test_jitter_is_bounded_and_never_exceeds_the_cap() -> None:
    assert breaker_delay(0, 1.0) == BREAKER_BASE * 2
    assert breaker_delay(1, 0.5) == timedelta(minutes=15)
    assert breaker_delay(20, 1.0) == BREAKER_MAX


@pytest.mark.parametrize(("streak", "jitter"), [(-1, 0.0), (0, -0.1), (0, 1.1)])
def test_out_of_range_arguments_are_rejected(streak: int, jitter: float) -> None:
    with pytest.raises(ValueError):
        breaker_delay(streak, jitter)


def test_reserve_statement_keeps_breaker_and_spacing_guards() -> None:
    sql = str(_RESERVE)
    assert "breaker_open_until IS NULL OR breaker_open_until <= now()" in sql
    assert "refilled_at <= now() - make_interval" in sql
    assert "RETURNING" in sql


def test_rates_split_keeps_the_total_and_gives_loved_a_quarter() -> None:
    common, loved = split_resolutions_per_hour(YTM_BACKGROUND_RESOLUTIONS_PER_HOUR, LOVED_BULK_RESOLUTION_MIN_SHARE)
    assert (common, loved) == (90.0, 30.0)
    assert common + loved == YTM_BACKGROUND_RESOLUTIONS_PER_HOUR


def test_resolution_classes_are_the_three_domain_values() -> None:
    assert {klass.value for klass in ResolutionClass} == {"mix", "loved_incremental", "loved_bulk"}


def test_reserve_moves_both_refill_marks_so_spacing_has_a_single_last_reservation() -> None:
    sql = str(_RESERVE)
    assert "refilled_at = now(), loved_refilled_at = now()" in sql


async def test_mix_has_no_demand_stamp() -> None:
    store = PostgresYtmBudgetStore(engine=None)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        await store.renew_loved_demand(ResolutionClass.MIX)
