"""Fase B del `LovedSyncRunner` (M22b S7-2a) con dobles en memoria."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import InterfaceError, OperationalError

from melora.lastfm.loved_like_writer import LikeWriteResult
from melora.lastfm.loved_outcome import LovedOutcome, LovedOutcomeKind
from melora.lastfm.loved_resolver import ResolveResult
from melora.lastfm.loved_sync_runner import LovedSyncRunner, LovedSyncRunnerSettings, LovedTurnResult
from melora.platform.errors import DatabaseUnavailableError

K = LovedOutcomeKind
BASE_NOW = datetime(2026, 11, 5, tzinfo=UTC)


@dataclass(frozen=True)
class Item:
    name: str
    user_id: str = "u1"
    artist_key: str = "ak"
    title_key: str = "tk"

    def __str__(self):
        return self.name


class FakeStore:
    def __init__(self, batch, error=None, settle_result=True, settle_error=None):
        self.batch = batch
        self.error = error
        self.settle_result = settle_result
        self.settle_error = settle_error
        self.limits: list[int] = []
        self.settled: list[tuple[object, LovedOutcome]] = []

    async def next_batch(self, limit):
        self.limits.append(limit)
        if self.error:
            raise self.error
        return self.batch

    async def settle(self, item, outcome, *, now, jitter):
        if self.settle_error:
            raise self.settle_error
        self.settled.append((item, outcome))
        return self.settle_result


class FakeResolver:
    """`script[item]` es la lista de salidas (o excepciones) que devuelve para ese ítem, en orden."""

    def __init__(self, script, settled=False):
        self.script = {key: list(values) for key, values in script.items()}
        self.settled = settled
        self.calls: list[tuple[str, datetime, float]] = []

    async def resolve(self, item, *, now, jitter):
        self.calls.append((item, now, jitter))
        step = self.script[item].pop(0)
        if isinstance(step, Exception):
            raise step
        return ResolveResult(step if isinstance(step, LovedOutcome) else LovedOutcome(step), settled=self.settled)


class FakeLikeWriter:
    def __init__(self, outcomes=None, error=None):
        self.outcomes = list(outcomes or [])
        self.error = error
        self.calls: list[tuple] = []

    async def apply_like(self, user_id, artist_key, title_key):
        self.calls.append((user_id, artist_key, title_key))
        if self.error:
            raise self.error
        return self.outcomes.pop(0) if self.outcomes else LikeWriteResult.IMPORTED


def build(
    items,
    script,
    *,
    settings=None,
    store_error=None,
    monotonic=None,
    settled=False,
    settle_result=True,
    settle_error=None,
    like_writer=None,
    notify=None,
):
    store = FakeStore(items, store_error, settle_result, settle_error)
    resolver = FakeResolver(script, settled)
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
        like_writer=like_writer,
        notify=notify,
        settings=settings or LovedSyncRunnerSettings(),
        resolver=resolver,
        db_now=db_now,
        jitter=lambda: float(next(jitters)),
        sleep=sleep,
        **kwargs,
    )
    return runner, store, resolver, sleeps


async def run_phase_b(runner, result):
    """La fase B recibe el lector de hora; aquí, el que `build` inyectó en el constructor."""
    await runner.run_phase_b(result, runner._db_now)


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
    await run_phase_b(runner, result)
    assert getattr(result, field) == (2 if kind is K.RESOLVED else 1)
    assert len(resolver.calls) == 2
    assert not result.provider_halted


async def test_wait_with_date_is_counted_as_wait():
    wait = LovedOutcome(K.WAIT, until=BASE_NOW)
    runner, _, _, _ = build(["a", "b"], {"a": [wait], "b": [K.WAIT]})
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert result.waits == 2


async def test_spacing_sleeps_at_most_five_seconds_and_retries_the_same_item_once():
    spacing = LovedOutcome(K.SPACING, wait_seconds=42)
    runner, _, resolver, sleeps = build(["a", "b"], {"a": [spacing, K.RESOLVED], "b": [K.RESOLVED]})
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert sleeps == [5]
    assert [call[0] for call in resolver.calls] == ["a", "a", "b"]
    assert result.resolved == 2
    assert result.spacing == 0


async def test_spacing_shorter_than_five_sleeps_only_that_long():
    runner, _, _, sleeps = build(["a"], {"a": [LovedOutcome(K.SPACING, wait_seconds=1.5), K.RESOLVED]})
    await run_phase_b(runner, LovedTurnResult())
    assert sleeps == [1.5]


async def test_spacing_twice_gives_up_on_that_item_and_continues():
    spacing = LovedOutcome(K.SPACING, wait_seconds=3)
    runner, _, resolver, sleeps = build(["a", "b"], {"a": [spacing, spacing], "b": [K.RESOLVED]})
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert sleeps == [3]
    assert [call[0] for call in resolver.calls] == ["a", "a", "b"]
    assert result.spacing == 1
    assert result.resolved == 1


async def test_rate_limited_halts_the_phase():
    runner, _, resolver, _ = build(["a", "b", "c"], {"a": [K.RESOLVED], "b": [K.RATE_LIMITED], "c": [K.RESOLVED]})
    result = LovedTurnResult()
    await run_phase_b(runner, result)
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
    await run_phase_b(runner, result)
    assert result.step_budget_exhausted is True
    assert [call[0] for call in resolver.calls] == ["a"]


async def test_budget_not_exhausted_flag_stays_false_when_batch_finishes():
    runner, _, _, _ = build(["a"], {"a": [K.RESOLVED]})
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert result.step_budget_exhausted is False


async def test_next_batch_receives_resolutions_per_turn():
    runner, store, _, _ = build([], {}, settings=LovedSyncRunnerSettings(resolutions_per_turn=7))
    await run_phase_b(runner, LovedTurnResult())
    assert store.limits == [7]


async def test_now_comes_from_db_now_for_every_item_and_attempt():
    spacing = LovedOutcome(K.SPACING, wait_seconds=1)
    runner, _, resolver, _ = build(["a", "b"], {"a": [spacing, K.RESOLVED], "b": [K.RESOLVED]})
    await run_phase_b(runner, LovedTurnResult())
    assert [call[1] for call in resolver.calls] == [BASE_NOW + timedelta(seconds=n) for n in (1, 2, 3)]
    assert [call[2] for call in resolver.calls] == [1.0, 2.0, 3.0]


async def test_database_unavailable_in_resolve_counts_error_and_halts():
    runner, _, resolver, _ = build(["a", "b"], {"a": [DatabaseUnavailableError()], "b": [K.RESOLVED]})
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert result.errors == 1
    assert len(resolver.calls) == 1


async def test_database_unavailable_in_next_batch_counts_error():
    runner, _, resolver, _ = build(["a"], {}, store_error=DatabaseUnavailableError())
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert result.errors == 1
    assert resolver.calls == []


async def test_other_exception_writes_transient_continues_and_logs_only_the_type(caplog):
    secret, other = Item("Artista Secreto"), Item("b", user_id="u2")
    runner, store, resolver, _ = build(
        [secret, other], {secret: [ValueError("Artista Secreto")], other: [K.NO_MATCH]}
    )
    result = LovedTurnResult()
    with caplog.at_level(logging.DEBUG):
        await run_phase_b(runner, result)
    assert result.errors == 1
    assert len(resolver.calls) == 2
    assert [(item, outcome.kind) for item, outcome in store.settled] == [(secret, K.TRANSIENT)]
    assert "ValueError" in caplog.text
    assert "Artista Secreto" not in caplog.text


async def test_safety_net_that_settles_notifies_each_user_once():
    a, b = Item("a"), Item("b", user_id="u2")
    notified = []

    async def notify(user_id):
        notified.append(user_id)

    runner, _, _, _ = build([a, b], {a: [RuntimeError()], b: [RuntimeError()]}, notify=notify)
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert sorted(notified) == ["u1", "u2"]
    assert result.notifications == 2
    assert result.errors == 2


async def test_safety_net_not_settled_does_not_notify():
    a = Item("a")
    notified = []

    async def notify(user_id):
        notified.append(user_id)

    runner, store, _, _ = build([a], {a: [RuntimeError()]}, settle_result=False, notify=notify)
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert len(store.settled) == 1
    assert notified == []


async def test_failing_safety_net_halts_the_phase(caplog):
    a, b = Item("a"), Item("b")
    runner, _, resolver, _ = build([a, b], {a: [RuntimeError()]}, settle_error=OSError("x"))
    result = LovedTurnResult()
    with caplog.at_level(logging.DEBUG):
        await run_phase_b(runner, result)
    assert len(resolver.calls) == 1
    assert result.errors == 1
    assert "OSError" in caplog.text


async def test_resolved_and_settled_applies_the_like_at_once_and_counts_it():
    a = Item("a", user_id="u7", artist_key="ar", title_key="ti")
    writer = FakeLikeWriter([LikeWriteResult.IMPORTED])
    notified = []

    async def notify(user_id):
        notified.append(user_id)

    runner, _, _, _ = build([a], {a: [K.RESOLVED]}, settled=True, like_writer=writer, notify=notify)
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert writer.calls == [("u7", "ar", "ti")]
    assert result.likes_imported == 1
    assert notified == ["u7"]


@pytest.mark.parametrize(
    ("write", "field"),
    [
        (LikeWriteResult.IMPORTED, "likes_imported"),
        (LikeWriteResult.ALREADY_LIKED, "likes_already"),
        (LikeWriteResult.ABORTED_SIGNAL_GONE, "likes_signal_gone"),
    ],
)
async def test_like_counters(write, field):
    a = Item("a")
    runner, _, _, _ = build(
        [a], {a: [K.RESOLVED]}, settled=True, like_writer=FakeLikeWriter([write]), notify=_noop_notify
    )
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert getattr(result, field) == 1


async def _noop_notify(user_id):
    return None


async def test_resolved_not_settled_does_not_like():
    a = Item("a")
    writer = FakeLikeWriter()
    runner, _, _, _ = build([a], {a: [K.RESOLVED]}, settled=False, like_writer=writer)
    await run_phase_b(runner, LovedTurnResult())
    assert writer.calls == []


async def test_like_writer_failure_counts_error_and_does_not_halt(caplog):
    a, b = Item("a"), Item("b")
    writer = FakeLikeWriter(error=RuntimeError("Artista Secreto"))
    runner, _, resolver, _ = build(
        [a, b], {a: [K.RESOLVED], b: [K.RESOLVED]}, settled=True, like_writer=writer, notify=_noop_notify
    )
    result = LovedTurnResult()
    with caplog.at_level(logging.DEBUG):
        await run_phase_b(runner, result)
    assert result.errors == 2
    assert len(resolver.calls) == 2
    assert "RuntimeError" in caplog.text
    assert "Artista Secreto" not in caplog.text


async def test_notifies_per_changed_item_never_for_wait_or_unsettled():
    a1, a2, w, ns = Item("a1"), Item("a2"), Item("w", user_id="u2"), Item("ns", user_id="u3")
    notified = []

    async def notify(user_id):
        notified.append(user_id)

    runner, _, resolver, _ = build(
        [a1, a2, w],
        {a1: [K.NO_MATCH], a2: [K.NEEDS_PICK], w: [K.WAIT]},
        settled=True,
        notify=notify,
    )
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert notified == ["u1", "u1"]
    assert result.notifications == 2

    runner, _, _, _ = build([ns], {ns: [K.NO_MATCH]}, settled=False, notify=notify)
    await run_phase_b(runner, LovedTurnResult())
    assert notified == ["u1", "u1"]


async def test_one_item_that_settles_and_likes_notifies_its_user_once():
    a = Item("a", user_id="u7")
    notified = []

    async def notify(user_id):
        notified.append(user_id)

    runner, _, _, _ = build(
        [a], {a: [K.RESOLVED]}, settled=True, like_writer=FakeLikeWriter([LikeWriteResult.IMPORTED]), notify=notify
    )
    await run_phase_b(runner, LovedTurnResult())
    assert notified == ["u7"]


async def test_notify_of_a_settled_item_goes_out_before_resolving_the_next_one():
    a, b = Item("a"), Item("b")
    order = []

    async def notify(user_id):
        order.append("notify")

    runner, _, resolver, _ = build([a, b], {a: [K.NO_MATCH], b: [K.NO_MATCH]}, settled=True, notify=notify)
    original = resolver.resolve

    async def spy(item, *, now, jitter):
        order.append("resolve")
        return await original(item, now=now, jitter=jitter)

    resolver.resolve = spy
    await run_phase_b(runner, LovedTurnResult())
    assert order == ["resolve", "notify", "resolve", "notify"]


async def test_safety_net_that_settles_counts_transient():
    a, b = Item("a"), Item("b", user_id="u2")
    runner, _, _, _ = build([a, b], {a: [RuntimeError()], b: [RuntimeError()]}, notify=_noop_notify)
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert result.transient == 2

    runner, _, _, _ = build([a], {a: [RuntimeError()]}, settle_result=False, notify=_noop_notify)
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert result.transient == 0


@pytest.mark.parametrize("error", [OperationalError("s", {}, Exception()), InterfaceError("s", {}, Exception()), OSError("x")])
async def test_raw_database_errors_in_resolve_count_error_and_halt(error):
    runner, store, resolver, _ = build(["a", "b"], {"a": [error], "b": [K.RESOLVED]})
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert result.errors == 1
    assert len(resolver.calls) == 1
    assert store.settled == []


async def test_raw_database_error_in_next_batch_counts_error():
    runner, _, resolver, _ = build(["a"], {}, store_error=OperationalError("s", {}, Exception()))
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert result.errors == 1
    assert resolver.calls == []


async def test_raw_database_error_in_immediate_like_halts_the_phase():
    a, b = Item("a"), Item("b")
    writer = FakeLikeWriter(error=OperationalError("s", {}, Exception()))
    notified = []

    async def notify(user_id):
        notified.append(user_id)

    runner, _, resolver, _ = build(
        [a, b], {a: [K.RESOLVED], b: [K.RESOLVED]}, settled=True, like_writer=writer, notify=notify
    )
    result = LovedTurnResult()
    await run_phase_b(runner, result)
    assert result.errors == 1
    assert len(resolver.calls) == 1
    # El ítem ya asentado sí se confirmó: lo avisa el barrido del `finally`.
    assert notified == ["u1"]
    assert result.notifications == 1


async def test_notify_failure_is_logged_and_does_not_count(caplog):
    a = Item("a")

    async def notify(user_id):
        raise RuntimeError("x")

    runner, _, _, _ = build([a], {a: [K.NO_MATCH]}, settled=True, notify=notify)
    result = LovedTurnResult()
    with caplog.at_level(logging.DEBUG):
        await run_phase_b(runner, result)
    assert result.notifications == 0
    assert "RuntimeError" in caplog.text
