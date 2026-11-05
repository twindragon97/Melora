"""U de M22b S7-c1 (D-319): `LovedPickFollowUp.after_choice` con dobles."""

from __future__ import annotations

import asyncio
import logging
import uuid

import pytest

from melora.lastfm.loved_like_writer import LikeWriteResult
from melora.lastfm.loved_pick_follow_up import LovedPickFollowUp
from melora.matching.service import ChoiceOutcome

_USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
_RESOLUTION = uuid.UUID("33333333-3333-3333-3333-333333333333")
_KEYS = [("secretartistkey", "secrettitlekey"), ("a2", "t2")]


class _Store:
    def __init__(self, keys=_KEYS, settled=1, closed=1, fail_on: str | None = None) -> None:
        self.keys, self.settled, self.closed, self.fail_on = keys, settled, closed, fail_on
        self.calls: list[tuple] = []

    def _maybe_fail(self, name: str) -> None:
        if self.fail_on == name:
            raise RuntimeError(f"boom {_KEYS[0][0]}")

    async def keys_for_resolution(self, user_id, resolution_id):
        self.calls.append(("keys", user_id, resolution_id))
        self._maybe_fail("keys")
        return self.keys

    async def settle_resolved_picks(self, user_id):
        self.calls.append(("settle", user_id))
        self._maybe_fail("settle")
        return self.settled

    async def close_abandoned_picks(self, user_id):
        self.calls.append(("close", user_id))
        self._maybe_fail("close")
        return self.closed


class _Writer:
    def __init__(self, result=LikeWriteResult.IMPORTED, fail: bool = False) -> None:
        self.result, self.fail = result, fail
        self.calls: list[tuple] = []

    async def apply_like(self, user_id, artist_key, title_key):
        self.calls.append((user_id, artist_key, title_key))
        if self.fail:
            raise RuntimeError(f"boom {artist_key}")
        return self.result


class _Notify:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[uuid.UUID] = []
        self.fail = fail

    async def __call__(self, user_id):
        self.calls.append(user_id)
        if self.fail:
            raise RuntimeError("boom notify")


def _run(store, writer, notify, outcome) -> None:
    follow_up = LovedPickFollowUp(store, writer, notify)  # type: ignore[arg-type]
    asyncio.run(follow_up.after_choice(_USER, _RESOLUTION, outcome))


def test_not_a_loved_pick_does_nothing_and_does_not_notify() -> None:
    store, writer, notify = _Store(keys=[]), _Writer(), _Notify()
    for outcome in ChoiceOutcome:
        _run(store, writer, notify, outcome)
    assert [call[0] for call in store.calls] == ["keys", "keys"]
    assert writer.calls == [] and notify.calls == []


def test_confirmed_settles_likes_each_key_and_notifies() -> None:
    store, writer, notify = _Store(), _Writer(), _Notify()
    _run(store, writer, notify, ChoiceOutcome.CONFIRMED)
    assert store.calls == [("keys", _USER, _RESOLUTION), ("settle", _USER)]
    assert writer.calls == [(_USER, *key) for key in _KEYS]
    assert notify.calls == [_USER]


def test_dismissed_closes_and_notifies_without_liking() -> None:
    store, writer, notify = _Store(), _Writer(), _Notify()
    _run(store, writer, notify, ChoiceOutcome.DISMISSED)
    assert store.calls == [("keys", _USER, _RESOLUTION), ("close", _USER)]
    assert writer.calls == []
    assert notify.calls == [_USER]


def test_nothing_changed_does_not_notify() -> None:
    notify = _Notify()
    _run(_Store(settled=0), _Writer(LikeWriteResult.NOT_APPLICABLE), notify, ChoiceOutcome.CONFIRMED)
    _run(_Store(closed=0), _Writer(), notify, ChoiceOutcome.DISMISSED)
    assert notify.calls == []


@pytest.mark.parametrize("result", [LikeWriteResult.IMPORTED, LikeWriteResult.ALREADY_LIKED, LikeWriteResult.ABORTED_SIGNAL_GONE])
def test_a_like_result_that_changes_the_card_notifies_even_if_nothing_settled(result) -> None:
    notify = _Notify()
    _run(_Store(settled=0), _Writer(result), notify, ChoiceOutcome.CONFIRMED)
    assert notify.calls == [_USER]


def test_aborted_unlinked_does_not_change_the_card() -> None:
    notify = _Notify()
    _run(_Store(settled=0), _Writer(LikeWriteResult.ABORTED_UNLINKED), notify, ChoiceOutcome.CONFIRMED)
    assert notify.calls == []


@pytest.mark.parametrize(
    ("outcome", "store_fail", "writer_fail", "notify_fail"),
    [
        (ChoiceOutcome.CONFIRMED, "keys", False, False),
        (ChoiceOutcome.CONFIRMED, "settle", False, False),
        (ChoiceOutcome.CONFIRMED, None, True, False),
        (ChoiceOutcome.CONFIRMED, None, False, True),
        (ChoiceOutcome.DISMISSED, "close", False, False),
        (ChoiceOutcome.DISMISSED, None, False, True),
    ],
)
def test_any_failure_is_swallowed_and_the_log_carries_no_keys(
    caplog, outcome, store_fail, writer_fail, notify_fail
) -> None:
    with caplog.at_level(logging.DEBUG):
        _run(_Store(fail_on=store_fail), _Writer(fail=writer_fail), _Notify(fail=notify_fail), outcome)
    text = " ".join(record.getMessage() for record in caplog.records)
    assert "RuntimeError" in text
    assert "secretartistkey" not in text and "secrettitlekey" not in text
    assert all(record.exc_info is None for record in caplog.records)
