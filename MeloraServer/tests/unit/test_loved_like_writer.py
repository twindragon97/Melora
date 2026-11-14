"""Escritor del like de una loved (M22b S5): caminos, abortos sin escritura, pista viva y aislamiento por usuario."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from melora.lastfm.loved_like_writer import (
    _INSERT_LIKE,
    _LINK_STATUS,
    _LOCK_ITEM,
    _SET_OUTCOME,
    _SIGNAL_EXISTS,
    _UPSERT_LOVE_SENT,
    LikeWriteResult,
    LovedLikeWriter,
)

_WRITES = (_INSERT_LIKE, _UPSERT_LOVE_SENT, _SET_OUTCOME)


class FakeResult:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class FakeConnection:
    def __init__(self, item, signal=True, linked=True, like_inserted=True, merges=None):
        self.item = item
        self.signal = signal
        self.linked = linked
        self.like_inserted = like_inserted
        self.merges = merges or {}
        self.executed: list = []

    async def execute(self, statement, params):
        self.executed.append((statement, params))
        if statement is _LOCK_ITEM:
            return FakeResult(self.item)
        if statement is _SIGNAL_EXISTS:
            return FakeResult((1,) if self.signal else None)
        if statement is _LINK_STATUS:
            return FakeResult(("linked",) if self.linked else None)
        if statement is _INSERT_LIKE:
            return FakeResult((params["track_id"],) if self.like_inserted else None)
        return FakeResult(None)

    async def scalar(self, statement, params):
        return self.merges.get(params["track_id"])

    def written(self):
        return [(s, p) for s, p in self.executed if s in _WRITES]


class FakeBegin:
    def __init__(self, connection):
        self._connection = connection

    async def __aenter__(self):
        return self._connection

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeEngine:
    def __init__(self, connection):
        self.connection = connection

    def begin(self):
        return FakeBegin(self.connection)


LOVED_AT = datetime(2024, 3, 1, tzinfo=timezone.utc)
USER = uuid.uuid4()


def make_item(track_id=None):
    return SimpleNamespace(
        track_id=track_id or uuid.uuid4(), artist_name="AC/DC", title="Back In Black", loved_at=LOVED_AT
    )


async def apply(connection):
    return await LovedLikeWriter(FakeEngine(connection)).apply_like(USER, "ac/dc", "back in black")


@pytest.mark.asyncio
async def test_imported_writes_like_love_sent_and_outcome():
    item = make_item()
    connection = FakeConnection(item)

    assert await apply(connection) is LikeWriteResult.IMPORTED

    by_statement = {s: p for s, p in connection.written()}
    assert by_statement[_INSERT_LIKE]["loved_at"] == LOVED_AT
    assert by_statement[_INSERT_LIKE]["track_id"] == item.track_id
    assert by_statement[_UPSERT_LOVE_SENT]["artist"] == "AC/DC"
    assert by_statement[_UPSERT_LOVE_SENT]["track"] == "Back In Black"
    assert by_statement[_SET_OUTCOME]["like_outcome"] == "imported"


@pytest.mark.asyncio
async def test_already_liked_keeps_existing_like_and_records_outcome():
    connection = FakeConnection(make_item(), like_inserted=False)

    assert await apply(connection) is LikeWriteResult.ALREADY_LIKED

    outcome = [p for s, p in connection.written() if s is _SET_OUTCOME][0]
    assert outcome["like_outcome"] == "already_liked"
    assert "DO NOTHING" in _INSERT_LIKE.text  # la fecha del like previo no cambia


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"signal": False}, LikeWriteResult.ABORTED_SIGNAL_GONE),
        ({"linked": False}, LikeWriteResult.ABORTED_UNLINKED),
    ],
)
async def test_abort_writes_nothing(kwargs, expected):
    connection = FakeConnection(make_item(), **kwargs)

    assert await apply(connection) is expected
    assert connection.written() == []


@pytest.mark.asyncio
async def test_not_applicable_when_item_is_not_lockable_writes_nothing():
    connection = FakeConnection(None)

    assert await apply(connection) is LikeWriteResult.NOT_APPLICABLE
    assert [s for s, _ in connection.executed] == [_LINK_STATUS, _LOCK_ITEM]


@pytest.mark.asyncio
async def test_link_is_locked_for_share_before_the_item():
    connection = FakeConnection(make_item())

    await apply(connection)

    statements = [s for s, _ in connection.executed]
    assert "FOR SHARE" in _LINK_STATUS.text
    assert statements.index(_LINK_STATUS) < statements.index(_LOCK_ITEM)


@pytest.mark.asyncio
async def test_unlinked_user_aborts_before_touching_the_item():
    connection = FakeConnection(None, linked=False)

    assert await apply(connection) is LikeWriteResult.ABORTED_UNLINKED
    assert [s for s, _ in connection.executed] == [_LINK_STATUS]


@pytest.mark.asyncio
async def test_link_not_in_linked_status_aborts():
    class OtherStatus(FakeConnection):
        async def execute(self, statement, params):
            if statement is _LINK_STATUS:
                self.executed.append((statement, params))
                return FakeResult(("auth_error",))  # el único estado real distinto de `linked` (0044)
            return await super().execute(statement, params)

    connection = OtherStatus(make_item())

    assert await apply(connection) is LikeWriteResult.ABORTED_UNLINKED
    assert connection.written() == []


@pytest.mark.asyncio
async def test_missing_loved_at_is_passed_as_none_and_defaults_to_now_in_sql():
    item = make_item()
    item.loved_at = None
    connection = FakeConnection(item)

    await apply(connection)

    by_statement = {s: p for s, p in connection.written()}
    assert by_statement[_INSERT_LIKE]["loved_at"] is None
    assert "COALESCE(:loved_at, now())" in _INSERT_LIKE.text


def test_love_sent_conflict_does_not_touch_sent_at():
    update_clause = _UPSERT_LOVE_SENT.text.split("DO UPDATE SET")[1]
    assert "sent_at" not in update_clause
    assert "sent_at" in _UPSERT_LOVE_SENT.text.split("DO UPDATE SET")[0]  # el INSERT sí lo fija


@pytest.mark.asyncio
async def test_merged_track_uses_the_live_track_everywhere():
    old, live = uuid.uuid4(), uuid.uuid4()
    connection = FakeConnection(make_item(old), merges={old: live})

    await apply(connection)

    assert {p["track_id"] for _, p in connection.written()} == {live}


@pytest.mark.asyncio
async def test_every_write_carries_the_item_user_id():
    connection = FakeConnection(make_item())

    await apply(connection)

    assert len(connection.written()) == 3
    assert all(p["user_id"] == USER for _, p in connection.executed)
    for statement in _WRITES:
        assert ":user_id" in statement.text


def test_only_imported_already_liked_and_signal_gone_change_the_card():
    from melora.lastfm.loved_like_writer import RESULTS_THAT_CHANGE_CARD, LikeWriteResult

    assert RESULTS_THAT_CHANGE_CARD == {
        LikeWriteResult.IMPORTED,
        LikeWriteResult.ALREADY_LIKED,
        LikeWriteResult.ABORTED_SIGNAL_GONE,
    }


@pytest.fixture(autouse=True)
def _lock_live_track_without_database(monkeypatch):
    # M24d S5: el bloqueo `FOR KEY SHARE` contra la base real lo prueban los de integracion
    # (`test_merged_track_writers_lock.py`); aqui solo importa que se use el id que devuelve.
    async def fake_lock(connection, track_id):
        return connection.merges.get(track_id, track_id)

    monkeypatch.setattr("melora.lastfm.loved_like_writer.lock_live_track_id", fake_lock)
