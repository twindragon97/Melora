"""U de M22b S9-2: el lector de `LovedSyncInputs`, con una conexión de doble.

El SQL real contra `melora_ci` lo cubre la integración (pieza aparte).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import datetime, timezone

from melora.lastfm.loved_sync_status import LovedSyncInputs
from melora.lastfm.loved_sync_status_reader import read_loved_sync_inputs

_USER = uuid.UUID("33333333-3333-3333-3333-333333333333")
_NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
_INITIAL = datetime(2026, 11, 1, tzinfo=timezone.utc)
_SYNC_NOW = datetime(2026, 11, 5, 11, 58, tzinfo=timezone.utc)
_SUCCESS = datetime(2026, 11, 5, 11, 0, tzinfo=timezone.utc)
_FAILING = datetime(2026, 11, 4, tzinfo=timezone.utc)
# initial_completed_at, sync_now_at, total, added, pending, needs_pick, not_found, failed
_COUNTS_ROW = (_INITIAL, _SYNC_NOW, 10, 4, 3, 2, 1, 5)


class _Result:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class _Connection:
    def __init__(self, counts: tuple | None, signals: list[tuple]) -> None:
        self._counts = counts
        self._signals = signals
        self.executed: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.executed.append((sql, dict(params or {})))
        if "FROM lastfm_loved_sync" in sql:
            return _Result([self._counts] if self._counts is not None else [])
        return _Result(self._signals)


def _read(counts: tuple | None = _COUNTS_ROW, signals: list[tuple] | None = None):
    connection = _Connection(counts, signals or [])
    inputs = asyncio.run(read_loved_sync_inputs(connection, _USER, link_status="linked", now=_NOW))  # type: ignore[arg-type]
    return inputs, connection.executed


def _count_sql() -> str:
    return _read()[1][0][0]


def test_both_queries_are_scoped_to_the_user() -> None:
    _, executed = _read()
    assert len(executed) == 2
    for sql, params in executed:
        assert params["user_id"] == _USER
    assert "WHERE sync.user_id = :user_id" in executed[0][0]
    assert "ON item.user_id = sync.user_id" in executed[0][0]
    assert "WHERE user_id = :user_id" in executed[1][0]


def test_signal_query_reads_only_the_two_loved_signals_and_granted_columns() -> None:
    _, executed = _read()
    sql, params = executed[1]
    assert "FROM lastfm_signal_sync" in sql
    assert params["incremental_signal"] == "loved_incremental"
    assert params["full_signal"] == "loved_full"
    selected = sql.split("SELECT ")[1].split(" FROM")[0]
    granted = {"signal", "next_due_at", "last_success_at", "last_outcome", "consecutive_failures", "failing_since"}
    assert {column.strip() for column in selected.split(",")} <= granted


def test_added_counts_liked_items_not_removed_locally() -> None:
    sql = _count_sql()
    assert "FILTER (WHERE item.like_outcome IS NOT NULL AND item.removed_locally_at IS NULL) AS added" in sql


def test_each_count_uses_its_own_predicate() -> None:
    sql = _count_sql()
    assert "count(item.user_id) AS total" in sql
    for state, alias in (
        ("pending_resolution", "pending"),
        ("needs_pick", "needs_pick"),
        ("no_match", "not_found"),
        ("failed", "failed"),
    ):
        assert f"FILTER (WHERE item.resolution_state = '{state}') AS {alias}" in sql


def test_counts_follow_the_column_order_the_mapping_reads() -> None:
    select_list = _count_sql().split("SELECT ")[1].split(" FROM")[0]
    aliases = [re.split(r"\s+AS\s+|\.", part.strip())[-1] for part in select_list.split(", ")]
    assert aliases == [
        "initial_completed_at", "sync_now_at", "total", "added", "pending", "needs_pick", "not_found", "failed",
    ]


def test_maps_rows_to_inputs() -> None:
    signals = [
        ("loved_full", "malformed", _SUCCESS, None),
        ("loved_incremental", "unreadable", _SUCCESS, _FAILING),
    ]
    inputs, _ = _read(signals=signals)
    assert inputs == LovedSyncInputs(
        total=10,
        added=4,
        pending=3,
        needs_pick=2,
        not_found=1,
        failed=5,
        initial_completed_at=_INITIAL,
        sync_now_at=_SYNC_NOW,
        incremental_last_outcome="unreadable",
        incremental_last_success_at=_SUCCESS,
        incremental_failing_since=_FAILING,
        full_last_outcome="malformed",
        link_status="linked",
        now=_NOW,
    )


def test_returns_none_without_a_sync_row_and_skips_the_signal_query() -> None:
    inputs, executed = _read(counts=None)
    assert inputs is None
    assert len(executed) == 1


def test_missing_signal_rows_leave_their_fields_null() -> None:
    inputs, _ = _read(signals=[])
    assert inputs is not None
    assert inputs.incremental_last_outcome is None
    assert inputs.incremental_last_success_at is None
    assert inputs.incremental_failing_since is None
    assert inputs.full_last_outcome is None
    assert inputs.total == 10


def test_a_single_missing_signal_does_not_borrow_the_other() -> None:
    inputs, _ = _read(signals=[("loved_full", "ok", _SUCCESS, None)])
    assert inputs is not None
    assert inputs.full_last_outcome == "ok"
    assert inputs.incremental_last_outcome is None
