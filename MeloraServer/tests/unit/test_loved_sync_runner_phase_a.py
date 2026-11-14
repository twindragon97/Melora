"""Fase A del `LovedSyncRunner` (M22b S7-1) con dobles en memoria que anotan las llamadas."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import OperationalError

from melora.lastfm.loved_like_writer import LikeWriteResult
from melora.lastfm.loved_sync_runner import LovedSyncRunner, LovedSyncRunnerSettings, LovedTurnResult
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.live_track import TracksBusyError

SEEDED_BEFORE = datetime(2026, 11, 4, tzinfo=UTC)
SECRET_NAME = "Artista Secreto"

STEP_ORDER = [
    "seed_user",
    "mark_initial_completed",
    "reconcile_removed_locally",
    "settle_resolved_picks",
    "close_abandoned_picks",
    "resolved_without_like",
    "remove_unloved_without_like",
    "retry_failed_after_full_read",
]


class FakeStore:
    def __init__(self, users, *, returns=None, keys=None, fail=None):
        self.users = users
        self.calls: list[tuple[str, uuid.UUID]] = []
        self.returns = returns or {}
        self.keys = keys if keys is not None else []
        self.fail = fail or {}  # (nombre, user) -> excepción

    def _record(self, name, user_id):
        self.calls.append((name, user_id))
        error = self.fail.get((name, user_id))
        if error is not None:
            raise error

    async def users_to_sync(self):
        if "users_to_sync" in self.fail:
            raise self.fail["users_to_sync"]
        return self.users

    async def seed_user(self, user_id):
        self._record("seed_user", user_id)
        return self.returns.get("seed_user", 0)

    async def mark_initial_completed(self, user_id, seeded_before):
        assert seeded_before == SEEDED_BEFORE
        self._record("mark_initial_completed", user_id)
        return self.returns.get("mark_initial_completed", False)

    async def reconcile_removed_locally(self, user_id):
        self._record("reconcile_removed_locally", user_id)
        return self.returns.get("reconcile_removed_locally", (0, 0))

    async def settle_resolved_picks(self, user_id):
        self._record("settle_resolved_picks", user_id)
        return self.returns.get("settle_resolved_picks", 0)

    async def close_abandoned_picks(self, user_id):
        self._record("close_abandoned_picks", user_id)
        return self.returns.get("close_abandoned_picks", 0)

    async def resolved_without_like(self, user_id):
        self._record("resolved_without_like", user_id)
        return self.keys

    async def remove_unloved_without_like(self, user_id):
        self._record("remove_unloved_without_like", user_id)
        return self.returns.get("remove_unloved_without_like", 0)

    async def retry_failed_after_full_read(self, user_id):
        self._record("retry_failed_after_full_read", user_id)
        return self.returns.get("retry_failed_after_full_read", 0)


class FakeWriter:
    def __init__(self, outcomes=None):
        self.outcomes = list(outcomes or [])
        self.calls: list[tuple[uuid.UUID, str, str]] = []

    async def apply_like(self, user_id, artist_key, title_key):
        self.calls.append((user_id, artist_key, title_key))
        return self.outcomes.pop(0)


def build(store, writer=None, *, notify_error=None):
    notified: list[uuid.UUID] = []

    async def notify(user_id):
        notified.append(user_id)
        if notify_error is not None:
            raise notify_error

    runner = LovedSyncRunner(
        item_store=store,
        like_writer=writer or FakeWriter(),
        notify=notify,
        settings=LovedSyncRunnerSettings(),
    )
    return runner, notified


async def run(runner):
    result = LovedTurnResult()
    proceed = await runner.run_phase_a(SEEDED_BEFORE, result)
    return proceed, result


async def test_steps_run_in_the_exact_order_per_user_and_all_users_before_phase_b():
    first, second = uuid.uuid4(), uuid.uuid4()
    store = FakeStore([first, second])
    runner, _ = build(store)

    proceed, result = await run(runner)

    assert proceed is True
    assert result.users == 2
    expected = [(step, user) for user in (first, second) for step in STEP_ORDER]
    assert store.calls == expected


async def test_counters_are_filled_and_user_is_notified_once():
    user = uuid.uuid4()
    store = FakeStore(
        [user],
        returns={
            "seed_user": 3,
            "mark_initial_completed": True,
            "reconcile_removed_locally": (2, 1),
            "settle_resolved_picks": 4,
            "close_abandoned_picks": 5,
            "remove_unloved_without_like": 6,
            "retry_failed_after_full_read": 7,
        },
        keys=[("a", "1"), ("b", "2"), ("c", "3"), ("d", "4"), ("e", "5")],
    )
    writer = FakeWriter(
        [
            LikeWriteResult.IMPORTED,
            LikeWriteResult.ALREADY_LIKED,
            LikeWriteResult.NOT_APPLICABLE,
            LikeWriteResult.ABORTED_SIGNAL_GONE,
            LikeWriteResult.ABORTED_UNLINKED,
        ]
    )
    runner, notified = build(store, writer)

    _, result = await run(runner)

    assert (result.seeded, result.initial_completed) == (3, 1)
    assert (result.marked_removed, result.unmarked_removed) == (2, 1)
    assert (result.picks_settled, result.picks_closed) == (4, 5)
    assert (result.removed, result.retried_failed) == (6, 7)
    assert result.likes_imported == 1
    assert result.likes_already == 1
    assert result.likes_not_applicable == 2
    assert result.likes_signal_gone == 1
    assert result.errors == 0
    assert notified == [user]
    assert result.notifications == 1


async def test_writer_is_called_for_every_key_in_order():
    user = uuid.uuid4()
    keys = [("a", "1"), ("b", "2"), ("c", "3")]
    writer = FakeWriter([LikeWriteResult.IMPORTED] * 3)
    runner, _ = build(FakeStore([user], keys=keys), writer)

    await run(runner)

    assert writer.calls == [(user, a, t) for a, t in keys]


@pytest.mark.parametrize("outcome", [LikeWriteResult.NOT_APPLICABLE, LikeWriteResult.ABORTED_UNLINKED])
async def test_not_applicable_and_unlinked_do_not_notify(outcome):
    user = uuid.uuid4()
    runner, notified = build(FakeStore([user], keys=[("a", "1")]), FakeWriter([outcome]))

    _, result = await run(runner)

    assert notified == []
    assert result.notifications == 0
    assert result.likes_not_applicable == 1


async def test_signal_gone_notifies():
    user = uuid.uuid4()
    runner, notified = build(FakeStore([user], keys=[("a", "1")]), FakeWriter([LikeWriteResult.ABORTED_SIGNAL_GONE]))

    await run(runner)

    assert notified == [user]


async def test_no_change_means_no_notification():
    runner, notified = build(FakeStore([uuid.uuid4()]))

    _, result = await run(runner)

    assert notified == []
    assert result.notifications == 0


async def test_a_user_that_raises_does_not_stop_the_next(caplog):
    broken, healthy = uuid.uuid4(), uuid.uuid4()
    store = FakeStore(
        [broken, healthy],
        returns={"seed_user": 1},
        fail={("reconcile_removed_locally", broken): RuntimeError(SECRET_NAME)},
    )
    runner, notified = build(store)

    with caplog.at_level(logging.DEBUG):
        proceed, result = await run(runner)

    assert proceed is True
    assert result.errors == 1
    assert ("retry_failed_after_full_read", healthy) in store.calls
    assert notified == [broken, healthy]
    assert "RuntimeError" in caplog.text
    assert SECRET_NAME not in caplog.text


async def test_a_user_that_raises_after_a_step_changed_the_card_is_still_notified():
    broken, healthy = uuid.uuid4(), uuid.uuid4()
    store = FakeStore(
        [broken, healthy],
        returns={"seed_user": 1},
        fail={("reconcile_removed_locally", broken): RuntimeError("boom")},
    )
    runner, notified = build(store)

    proceed, result = await run(runner)

    assert proceed is True
    assert result.errors == 1
    assert notified == [broken, healthy]
    assert ("retry_failed_after_full_read", healthy) in store.calls


async def test_tracks_busy_for_one_user_counts_the_error_and_does_not_abandon_the_turn():
    """El tope de 2 s de `lock_live_track_ids` (55P03) de un usuario no tira el turno de todos."""
    busy, healthy = uuid.uuid4(), uuid.uuid4()
    store = FakeStore([busy, healthy], fail={("seed_user", busy): TracksBusyError("busy")})
    runner, _ = build(store)

    proceed, result = await run(runner)

    assert proceed is True
    assert result.errors == 1
    assert result.users == 2
    assert ("retry_failed_after_full_read", healthy) in store.calls


async def test_database_unavailable_cuts_and_skips_phase_b():
    first, second = uuid.uuid4(), uuid.uuid4()
    store = FakeStore([first, second], fail={("seed_user", first): DatabaseUnavailableError("down")})
    runner, notified = build(store)

    proceed, result = await run(runner)

    assert proceed is False
    assert [user for _, user in store.calls] == [first]
    assert notified == []
    assert result.errors == 1


async def test_raw_operational_error_in_a_step_cuts_and_skips_phase_b():
    first, second = uuid.uuid4(), uuid.uuid4()
    store = FakeStore([first, second], fail={("seed_user", first): OperationalError("s", {}, Exception())})
    runner, notified = build(store)

    proceed, result = await run(runner)

    assert proceed is False
    assert [user for _, user in store.calls] == [first]
    assert notified == []
    assert result.errors == 1


async def test_raw_operational_error_listing_users_skips_phase_b():
    store = FakeStore([], fail={"users_to_sync": OperationalError("s", {}, Exception())})
    runner, _ = build(store)

    proceed, _ = await run(runner)

    assert proceed is False


async def test_database_unavailable_listing_users_skips_phase_b():
    store = FakeStore([], fail={"users_to_sync": DatabaseUnavailableError("down")})
    runner, _ = build(store)

    proceed, _ = await run(runner)

    assert proceed is False


async def test_notify_failure_does_not_lose_the_turn(caplog):
    first, second = uuid.uuid4(), uuid.uuid4()
    store = FakeStore([first, second], returns={"seed_user": 1})
    runner, notified = build(store, notify_error=ConnectionError(SECRET_NAME))

    with caplog.at_level(logging.DEBUG):
        proceed, result = await run(runner)

    assert proceed is True
    assert notified == [first, second]
    assert result.notifications == 0
    assert result.seeded == 2
    assert "ConnectionError" in caplog.text
    assert SECRET_NAME not in caplog.text


async def test_logs_never_contain_the_item_or_names(caplog):
    user = uuid.uuid4()
    store = FakeStore(
        [user], keys=[(SECRET_NAME, "titulo")], fail={("retry_failed_after_full_read", user): ValueError(SECRET_NAME)}
    )
    runner, _ = build(store, FakeWriter([LikeWriteResult.IMPORTED]))

    with caplog.at_level(logging.DEBUG):
        await run(runner)

    assert SECRET_NAME not in caplog.text
    assert "titulo" not in caplog.text
    assert "LovedItem" not in caplog.text
