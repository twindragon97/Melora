"""Fase B del `LovedSyncRunner` (M22b S7-2a) con dobles en memoria."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest

from melora.lastfm.loved_outcome import LovedOutcome, LovedOutcomeKind
from melora.lastfm.loved_resolver import ResolveResult
from melora.lastfm.loved_sync_runner import LovedSyncRunner, LovedSyncRunnerSettings, LovedTurnResult
from melora.platform.errors import DatabaseUnavailableError

K = LovedOutcomeKind
BASE_NOW = datetime(2026, 11, 5, tzinfo=UTC)


class FakeStore:
    def __init__(self, batch, error=None):
        self.batch = batch
        self.error = error
        self.limits: list[int] = []

    async def next_batch(self, limit):
        self.limits.append(limit)
        if self.error:
            raise self.error
        return self.batch


class FakeResolver:
    """`script[item]` es la lista de salidas (o excepciones) que devuelve para ese ítem, en orden."""

    def __init__(self, script):
        self.script = {key: list(values) for key, values in script.items()}
        self.calls: list[tuple[str, datetime, float]] = []

    async def resolve(self, item, *, now, jitter):
        self.calls.append((item, now, jitter))
        step = self.script[item].pop(0)
        if isinstance(step, Exception):
            raise step
        return ResolveResult(step if isinstance(step, LovedOutcome) else LovedOutcome(step), settled=False)


def build(items, script, *, settings=None, store_error=None, monotonic=None):
    store = FakeStore(items, store_error)
    resolver = FakeResolver(script)
    sleeps: list[float] = []
    now_calls = []
    jitters = iter(range(1, 100))

    async def db_now():
        now_calls.append(1)
        return BASE_NOW + timedelta(seconds=len(now_calls))

    async def sleep(seconds):
        sleeps.append(seconds)

    kwargs = {}
    if monotonic is not None:
        kwargs["monotonic"] = monotonic
    runner = LovedSyncRunner(
        item_store=store,
        like_writer=None,
        notify=None,
        settings=settings or LovedSyncRunnerSettings(),
        resolver=resolver,
        db_now=db_now,
        jitter=lambda: float(next(jitters)),
        sleep=sleep,
        **kwargs,
    )
    return runner, store, resolver, sleeps


@pytest.mark.parametrize(
    ("kind", "field"),
    [
        (K.RESOLVED, "resolved"),
        (K.NEEDS_PICK, "needs_pick"),
        (K.NO_MATCH, "no_match"),
        (K.TRANSIENT, "transient"),
        (K.NO_BUDGET, "no_budget"),
        (K.WAIT, "waits"),
    ],
)
async def test_each_outcome_is_counted_and_the_batch_continues(kind, field):
    runner, _, resolver, _ = build(["a", "b"], {"a": [kind], "b": [K.RESOLVED]})
    result = LovedTurnResult()
    await runner.run_phase_b(result)
    assert getattr(result, field) == (2 if kind is K.RESOLVED else 1)
    assert len(resolver.calls) == 2
    assert not result.provider_halted


async def test_wait_with_date_is_counted_as_wait():
    wait = LovedOutcome(K.WAIT, until=BASE_NOW)
    runner, _, _, _ = build(["a", "b"], {"a": [wait], "b": [K.WAIT]})
    result = LovedTurnResult()
    await runner.run_phase_b(result)
    assert result.waits == 2


async def test_spacing_sleeps_at_most_five_seconds_and_retries_the_same_item_once():
    spacing = LovedOutcome(K.SPACING, wait_seconds=42)
    runner, _, resolver, sleeps = build(["a", "b"], {"a": [spacing, K.RESOLVED], "b": [K.RESOLVED]})
    result = LovedTurnResult()
    await runner.run_phase_b(result)
    assert sleeps == [5]
    assert [call[0] for call in resolver.calls] == ["a", "a", "b"]
    assert result.resolved == 2
    assert result.spacing == 0


async def test_spacing_shorter_than_five_sleeps_only_that_long():
    runner, _, _, sleeps = build(["a"], {"a": [LovedOutcome(K.SPACING, wait_seconds=1.5), K.RESOLVED]})
    await runner.run_phase_b(LovedTurnResult())
    assert sleeps == [1.5]


async def test_spacing_twice_gives_up_on_that_item_and_continues():
    spacing = LovedOutcome(K.SPACING, wait_seconds=3)
    runner, _, resolver, sleeps = build(["a", "b"], {"a": [spacing, spacing], "b": [K.RESOLVED]})
    result = LovedTurnResult()
    await runner.run_phase_b(result)
    assert sleeps == [3]
    assert [call[0] for call in resolver.calls] == ["a", "a", "b"]
    assert result.spacing == 1
    assert result.resolved == 1


async def test_rate_limited_halts_the_phase():
    runner, _, resolver, _ = build(["a", "b", "c"], {"a": [K.RESOLVED], "b": [K.RATE_LIMITED], "c": [K.RESOLVED]})
    result = LovedTurnResult()
    await runner.run_phase_b(result)
    assert result.provider_halted is True
    assert [call[0] for call in resolver.calls] == ["a", "b"]
    assert result.resolved == 1


async def test_step_budget_stops_before_starting_another_item():
    ticks = iter([0.0, 10.0, 130.0, 131.0])
    settings = LovedSyncRunnerSettings(resolution_step_budget_seconds=120)
    runner, _, resolver, _ = build(
        ["a", "b", "c"], {"a": [K.RESOLVED], "b": [K.RESOLVED]}, settings=settings, monotonic=lambda: next(ticks)
    )
    result = LovedTurnResult()
    await runner.run_phase_b(result)
    assert result.step_budget_exhausted is True
    assert [call[0] for call in resolver.calls] == ["a"]


async def test_budget_not_exhausted_flag_stays_false_when_batch_finishes():
    runner, _, _, _ = build(["a"], {"a": [K.RESOLVED]})
    result = LovedTurnResult()
    await runner.run_phase_b(result)
    assert result.step_budget_exhausted is False


async def test_next_batch_receives_resolutions_per_turn():
    runner, store, _, _ = build([], {}, settings=LovedSyncRunnerSettings(resolutions_per_turn=7))
    await runner.run_phase_b(LovedTurnResult())
    assert store.limits == [7]


async def test_now_comes_from_db_now_for_every_item_and_attempt():
    spacing = LovedOutcome(K.SPACING, wait_seconds=1)
    runner, _, resolver, _ = build(["a", "b"], {"a": [spacing, K.RESOLVED], "b": [K.RESOLVED]})
    await runner.run_phase_b(LovedTurnResult())
    assert [call[1] for call in resolver.calls] == [BASE_NOW + timedelta(seconds=n) for n in (1, 2, 3)]
    assert [call[2] for call in resolver.calls] == [1.0, 2.0, 3.0]


async def test_database_unavailable_in_resolve_counts_error_and_halts():
    runner, _, resolver, _ = build(["a", "b"], {"a": [DatabaseUnavailableError()], "b": [K.RESOLVED]})
    result = LovedTurnResult()
    await runner.run_phase_b(result)
    assert result.errors == 1
    assert len(resolver.calls) == 1


async def test_database_unavailable_in_next_batch_counts_error():
    runner, _, resolver, _ = build(["a"], {}, store_error=DatabaseUnavailableError())
    result = LovedTurnResult()
    await runner.run_phase_b(result)
    assert result.errors == 1
    assert resolver.calls == []


async def test_other_exception_counts_error_halts_and_logs_only_the_type(caplog):
    runner, _, resolver, _ = build(["Artista Secreto", "b"], {"Artista Secreto": [ValueError("Artista Secreto")]})
    result = LovedTurnResult()
    with caplog.at_level(logging.DEBUG):
        await runner.run_phase_b(result)
    assert result.errors == 1
    assert len(resolver.calls) == 1
    assert "ValueError" in caplog.text
    assert "Artista Secreto" not in caplog.text
