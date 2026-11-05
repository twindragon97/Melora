"""U de M22b S3a: el SQL de siembra de `lastfm_loved_item`, con un motor de doble.

El SQL real contra `melora_ci` lo cubre la integración (pieza aparte).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from melora.lastfm.loved_item_store import LovedItem, LovedItemStore
from melora.lastfm.loved_outcome import LovedOutcome, LovedOutcomeKind
from melora.personalization.ytm_budget_store import ResolutionClass

_USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
# Columnas de `personalization_signal` que el rol `api` puede leer (GRANT de la 0048).
_GRANTED = {"user_id", "kind", "artist_key", "title_key", "artist_name", "title", "event_at", "normalizer_version"}


class _Result:
    rowcount = 3

    def all(self):
        return [(_USER,)]


class _LinkRow:
    def __init__(self, link_status: str | None) -> None:
        self._link_status = link_status

    def first(self):
        return None if self._link_status is None else (self._link_status,)


class _Connection:
    def __init__(self, executed: list[tuple[str, dict]], link_status: str | None = "linked") -> None:
        self._executed = executed
        self._link_status = link_status

    async def execute(self, statement, params=None):
        self._executed.append((str(statement), dict(params or {})))
        if "FROM lastfm_link" in str(statement):
            return _LinkRow(self._link_status)
        return _Result()


class _Engine:
    def __init__(self, link_status: str | None = "linked") -> None:
        self.executed: list[tuple[str, dict]] = []
        self.link_status = link_status

    @asynccontextmanager
    async def begin(self):
        yield _Connection(self.executed, self.link_status)

    connect = begin


def _seed(link_status: str | None = "linked") -> tuple[int, list[tuple[str, dict]]]:
    engine = _Engine(link_status)
    inserted = asyncio.run(LovedItemStore(engine).seed_user(_USER))  # type: ignore[arg-type]
    return inserted, engine.executed


def test_seed_returns_inserted_count_in_one_transaction() -> None:
    inserted, executed = _seed()
    assert inserted == 3
    assert [sql.split(" (")[0] for sql, _ in executed] == [
        "SELECT status FROM lastfm_link WHERE user_id = :user_id FOR SHARE",
        "INSERT INTO lastfm_loved_sync",
        "INSERT INTO lastfm_loved_item",
    ]


def test_seed_locks_the_link_before_anything_else() -> None:
    _, executed = _seed()
    assert executed[0][0].endswith("FROM lastfm_link WHERE user_id = :user_id FOR SHARE")
    assert executed[0][1] == {"user_id": _USER}


def test_seed_writes_nothing_without_a_linked_link() -> None:
    for link_status in (None, "auth_error"):
        inserted, executed = _seed(link_status)
        assert inserted == 0
        assert [sql for sql, _ in executed] == [executed[0][0]]
        assert "FROM lastfm_link" in executed[0][0]


def _seed_writes() -> list[tuple[str, dict]]:
    """Las sentencias de siembra, sin el bloqueo del vínculo que las precede."""
    return _seed()[1][1:]


def test_every_seed_statement_is_scoped_to_the_user() -> None:
    executed = _seed()[1]
    for _, params in executed:
        assert params["user_id"] == _USER
    sync_sql, item_sql = executed[1][0], executed[2][0]
    assert "VALUES (:user_id)" in sync_sql
    # Lectura de la instantánea y consulta de la fila de sync: ambas filtran por usuario.
    assert "signal.user_id = :user_id AND signal.kind = 'loved'" in item_sql
    assert "sync.user_id = :user_id" in item_sql
    assert "ON CONFLICT (user_id, artist_key, title_key) DO NOTHING" in item_sql


def test_class_is_bulk_until_initial_load_completed() -> None:
    item_sql, params = _seed_writes()[1]
    assert "sync.initial_completed_at IS NULL) THEN :bulk_class ELSE :incremental_class" in item_sql
    assert params["bulk_class"] == ResolutionClass.LOVED_BULK.value
    assert params["incremental_class"] == ResolutionClass.LOVED_INCREMENTAL.value


def test_only_granted_columns_are_read_from_the_snapshot() -> None:
    executed = _seed_writes()
    item_sql = executed[1][0]
    assert "SELECT *" not in item_sql
    read = set(re.findall(r"signal\.(\w+)", item_sql))
    assert read <= _GRANTED
    assert "personalization_signal" not in executed[0][0]


def test_users_to_sync_unions_loved_signals_and_sync_rows() -> None:
    engine = _Engine()
    users = asyncio.run(LovedItemStore(engine).users_to_sync())  # type: ignore[arg-type]
    assert users == [_USER]
    sql = engine.executed[0][0]
    assert "SELECT user_id FROM personalization_signal WHERE kind = 'loved'" in sql
    assert "UNION SELECT user_id FROM lastfm_loved_sync" in sql
    assert "*" not in sql


def _run(method: str) -> tuple[int, str, dict]:
    engine = _Engine()
    count = asyncio.run(getattr(LovedItemStore(engine), method)(_USER))  # type: ignore[arg-type]
    assert len(engine.executed) == 1
    sql, params = engine.executed[0]
    return count, sql, params


def test_cleanup_and_retry_scope_every_clause_to_the_user() -> None:
    _, cleanup_sql, cleanup_params = _run("remove_unloved_without_like")
    _, retry_sql, retry_params = _run("retry_failed_after_full_read")
    assert cleanup_params["user_id"] == _USER
    assert retry_params["user_id"] == _USER
    assert "item.user_id = :user_id" in cleanup_sql
    assert "signal.user_id = :user_id AND signal.kind = 'loved'" in cleanup_sql
    assert "item.user_id = :user_id" in retry_sql
    assert "full_read.user_id = :user_id" in retry_sql
    # match_resolution no tiene user_id: se une solo por el resolution_id del ítem del usuario.
    assert "resolution.id = item.resolution_id" in cleanup_sql


def test_cleanup_lists_exactly_the_deletable_states_and_never_resolved() -> None:
    count, sql, params = _run("remove_unloved_without_like")
    assert count == 3
    assert "item.resolution_state IN ('pending_resolution', 'no_match', 'failed')" in sql
    assert "item.resolution_state = 'needs_pick'" in sql
    # `resolved` solo se borra sin like aplicado; con `like_outcome` puesto no hay rama que lo alcance.
    assert sql.count("'resolved'") == 1
    assert "OR (item.resolution_state = 'resolved' AND item.like_outcome IS NULL))" in sql
    assert "like_outcome IS NOT NULL" not in sql
    assert params["dismissed_state"] == "dismissed"
    assert params["expired_state"] == "expired"
    assert "resolution.state IN (:dismissed_state, :expired_state)" in sql


def test_cleanup_treats_null_resolution_id_as_closed_case() -> None:
    _, sql, _ = _run("remove_unloved_without_like")
    assert "item.resolution_state = 'needs_pick' AND (item.resolution_id IS NULL OR NOT EXISTS" in sql


def test_cleanup_treats_foreign_resolution_as_closed_case() -> None:
    # A24: un expediente que no es del usuario cuenta como cerrado, y el criterio dismissed/expired solo mira los suyos.
    _, sql, _ = _run("remove_unloved_without_like")
    assert sql.count("resolution.requested_by_user_id = :user_id") == 2
    assert (
        "AND resolution.requested_by_user_id = :user_id "
        "AND resolution.state IN (:dismissed_state, :expired_state)"
    ) in sql


def test_settle_resolved_picks_takes_track_from_closed_case_for_the_user_only() -> None:
    count, sql, params = _run("settle_resolved_picks")
    assert count == 3
    assert params == {"user_id": _USER, "resolved_manual_state": "resolved_manual", "resolved_auto_state": "resolved_auto"}
    assert "item.user_id = :user_id" in sql
    assert "item.resolution_state = 'needs_pick'" in sql
    assert "resolution.id = item.resolution_id" in sql
    assert "resolution.track_id IS NOT NULL" in sql
    assert "resolution.requested_by_user_id = :user_id" in sql
    assert "SET resolution_state = 'resolved', track_id = resolution.track_id" in sql
    # La procedencia y el resultado del like no se tocan.
    assert "SET resolution_id" not in sql and ", resolution_id" not in sql
    assert "like_outcome" not in sql


def test_close_abandoned_picks_moves_only_orphan_or_dead_cases_to_no_match() -> None:
    count, sql, params = _run("close_abandoned_picks")
    assert count == 3
    assert params == {"user_id": _USER, "dismissed_state": "dismissed", "expired_state": "expired"}
    assert "SET resolution_state = 'no_match'" in sql
    assert "item.user_id = :user_id" in sql
    assert "item.resolution_state = 'needs_pick'" in sql
    assert "item.resolution_id IS NULL" in sql
    assert "resolution.state IN (:dismissed_state, :expired_state)" in sql
    # R48: lleve pista o no. A22: un expediente que no es del usuario también cierra.
    assert "track_id" not in sql
    assert "NOT EXISTS (SELECT 1 FROM match_resolution resolution WHERE resolution.id = item.resolution_id" in sql
    assert "resolution.requested_by_user_id = :user_id" in sql


def test_open_cases_match_neither_pick_transition() -> None:
    _, settle_sql, settle_params = _run("settle_resolved_picks")
    _, close_sql, close_params = _run("close_abandoned_picks")
    # R46: settle solo liquida expedientes en estado resolved_*; un abierto (`needs_choice`) no entra en ninguno.
    assert "resolution.state IN (:resolved_manual_state, :resolved_auto_state)" in settle_sql
    assert (settle_params["resolved_manual_state"], settle_params["resolved_auto_state"]) == (
        "resolved_manual",
        "resolved_auto",
    )
    assert "needs_choice" not in settle_sql + close_sql
    assert "needs_choice" not in settle_params.values()
    assert "needs_choice" not in close_params.values()
    assert set(close_params.values()) == {_USER, "dismissed", "expired"}


def test_retry_compares_against_loved_full_last_success() -> None:
    count, sql, params = _run("retry_failed_after_full_read")
    assert count == 3
    assert "full_read.signal = 'loved_full'" in sql
    assert "full_read.last_success_at > item.updated_at" in sql
    assert "item.resolution_state = 'failed'" in sql
    assert "SET resolution_state = 'pending_resolution', transient_failures = 0, not_before = NULL" in sql
    assert "updated_at = now()" in sql
    assert set(params) == {"user_id", "ok_outcome", "empty_outcome"}


def test_retry_requires_a_successful_full_read_outcome() -> None:
    _, sql, params = _run("retry_failed_after_full_read")
    assert "full_read.last_outcome IN (:ok_outcome, :empty_outcome)" in sql
    assert (params["ok_outcome"], params["empty_outcome"]) == ("ok", "empty")


_SEEDED_BEFORE = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)


def _mark_initial() -> tuple[bool, str, dict]:
    engine = _Engine()
    marked = asyncio.run(LovedItemStore(engine).mark_initial_completed(_USER, _SEEDED_BEFORE))  # type: ignore[arg-type]
    assert len(engine.executed) == 1
    sql, params = engine.executed[0]
    return marked, sql, params


def test_mark_initial_completed_is_one_update_that_returns_whether_one_row_changed() -> None:
    marked, sql, _ = _mark_initial()
    assert sql.startswith("UPDATE lastfm_loved_sync SET initial_completed_at = now()")
    assert sql.count("UPDATE") == 1
    assert marked is False  # el doble devuelve rowcount 3, no 1


def test_mark_initial_completed_is_true_only_when_exactly_one_row_changed(monkeypatch) -> None:
    for rowcount, expected in ((1, True), (0, False)):
        monkeypatch.setattr(_Result, "rowcount", rowcount)
        assert _mark_initial()[0] is expected


def test_mark_initial_completed_requires_the_four_conditions() -> None:
    _, sql, _ = _mark_initial()
    assert "initial_completed_at IS NULL" in sql
    assert "full_read.signal = 'loved_full'" in sql
    assert "full_read.last_success_at <= :seeded_before" in sql
    assert "full_read.last_outcome IN (:ok_outcome, :empty_outcome, :malformed_outcome)" in sql
    assert "pending.resolution_state = 'pending_resolution'" in sql
    assert "signal.kind = 'loved' AND NOT EXISTS (SELECT 1 FROM lastfm_loved_item seeded" in sql
    assert "seeded.artist_key = signal.artist_key AND seeded.title_key = signal.title_key" in sql


def test_mark_initial_completed_scopes_every_subselect_to_the_user() -> None:
    _, sql, params = _mark_initial()
    assert sql.count(":user_id") == 5
    for clause in (
        "WHERE user_id = :user_id",
        "full_read.user_id = :user_id",
        "pending.user_id = :user_id",
        "signal.user_id = :user_id",
        "seeded.user_id = :user_id",
    ):
        assert clause in sql
    assert params["user_id"] == _USER


def test_mark_initial_completed_binds_seeded_before_and_outcomes() -> None:
    _, _, params = _mark_initial()
    assert params == {
        "user_id": _USER,
        "seeded_before": _SEEDED_BEFORE,
        "ok_outcome": "ok",
        "empty_outcome": "empty",
        "malformed_outcome": "malformed",
    }


def test_mark_initial_completed_touches_updated_at() -> None:
    _, sql, _ = _mark_initial()
    assert sql.startswith("UPDATE lastfm_loved_sync SET initial_completed_at = now(), updated_at = now() ")


def test_retry_failed_does_not_accept_a_malformed_full_read() -> None:
    _, sql, params = _run("retry_failed_after_full_read")
    assert "malformed" not in sql
    assert "malformed" not in params.values()


class _BatchResult:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def all(self):
        return self._rows

    def scalar(self):
        return True


class _BatchConnection(_Connection):
    def __init__(self, executed: list[tuple[str, dict]], rows: list[tuple]) -> None:
        super().__init__(executed)
        self._rows = rows

    async def execute(self, statement, params=None):
        await super().execute(statement, params)
        return _BatchResult(self._rows)


class _BatchEngine(_Engine):
    def __init__(self, rows: list[tuple]) -> None:
        super().__init__()
        self._rows = rows

    @asynccontextmanager
    async def connect(self):
        yield _BatchConnection(self.executed, self._rows)


_LOVED_AT = datetime(2026, 11, 1, tzinfo=timezone.utc)


def _next_batch(rows: list[tuple] | None = None, limit: int = 20) -> tuple[list[LovedItem], str, dict]:
    engine = _BatchEngine(rows or [])
    items = asyncio.run(LovedItemStore(engine).next_batch(limit))  # type: ignore[arg-type]
    assert len(engine.executed) == 1
    sql, params = engine.executed[0]
    return items, sql, params


def test_next_batch_maps_rows_to_items_with_class_as_enum() -> None:
    row = (_USER, "ak", "tk", "Artist", "Title", _LOVED_AT, 2, "loved_bulk", None)
    items, _, _ = _next_batch([row])
    assert items == [LovedItem(_USER, "ak", "tk", "Artist", "Title", _LOVED_AT, 2, ResolutionClass.LOVED_BULK)]
    assert items[0].resolution_class is ResolutionClass.LOVED_BULK


def test_next_batch_returns_awaiting_duration_since_and_selects_it_at_both_levels() -> None:
    since = datetime(2026, 11, 2, tzinfo=timezone.utc)
    row = (_USER, "ak", "tk", "Artist", "Title", _LOVED_AT, 2, "loved_bulk", since)
    items, sql, _ = _next_batch([row])
    assert items[0].awaiting_duration_since == since
    assert sql.count("awaiting_duration_since") == 2
    assert "item.awaiting_duration_since" in sql and "ranked.awaiting_duration_since" in sql


def test_next_batch_binds_limit_and_puts_incremental_before_bulk() -> None:
    _, sql, params = _next_batch(limit=7)
    assert params["limit"] == 7
    assert params["incremental_class"] == "loved_incremental"
    assert sql.rstrip().endswith("LIMIT :limit")
    order = sql.split("ORDER BY CASE")[1]
    assert order.startswith(" WHEN ranked.resolution_class = :incremental_class THEN 0 ELSE 1 END, ranked.round_number")


def test_next_batch_round_robins_one_item_per_user_per_round() -> None:
    _, sql, _ = _next_batch()
    assert (
        "ROW_NUMBER() OVER (PARTITION BY item.user_id, item.resolution_class "
        "ORDER BY item.first_seen_at, item.artist_key, item.title_key) AS round_number"
    ) in sql
    assert "LEFT JOIN lastfm_loved_sync sync ON sync.user_id = ranked.user_id" in sql
    assert "ranked.round_number, sync.last_resolution_at NULLS FIRST, ranked.user_id" in sql
    # Cada fila lleva su user_id para que las escrituras posteriores filtren por él.
    assert "SELECT ranked.user_id," in sql


def test_next_batch_eligibility_checks_state_and_not_before() -> None:
    _, sql, _ = _next_batch()
    assert (
        "item.resolution_state = 'pending_resolution' "
        "AND (item.not_before IS NULL OR item.not_before <= now())"
    ) in sql


def _resolved_without_like(rows: list[tuple]) -> tuple[list[tuple[str, str]], str, dict]:
    engine = _BatchEngine(rows)
    keys = asyncio.run(LovedItemStore(engine).resolved_without_like(_USER))  # type: ignore[arg-type]
    assert len(engine.executed) == 1
    sql, params = engine.executed[0]
    return keys, sql, params


def test_resolved_without_like_returns_the_key_pairs_in_row_order() -> None:
    keys, _, _ = _resolved_without_like([("a1", "t1"), ("a2", "t2")])
    assert keys == [("a1", "t1"), ("a2", "t2")]
    assert _resolved_without_like([])[0] == []


def test_resolved_without_like_binds_only_the_user_and_filters_by_user() -> None:
    _, sql, params = _resolved_without_like([])
    assert params == {"user_id": _USER}
    assert "item.user_id = :user_id" in sql


def test_resolved_without_like_requires_resolved_state_and_no_like_outcome() -> None:
    _, sql, _ = _resolved_without_like([])
    assert "item.resolution_state = 'resolved'" in sql
    assert "item.like_outcome IS NULL" in sql
    assert sql.strip().startswith("SELECT item.artist_key, item.title_key FROM lastfm_loved_item")


def test_resolved_without_like_has_a_stable_order() -> None:
    _, sql, _ = _resolved_without_like([])
    assert sql.rstrip().endswith("ORDER BY item.loved_at NULLS LAST, item.artist_key, item.title_key")


_RESOLUTION = uuid.UUID("33333333-3333-3333-3333-333333333333")


def _keys_for_resolution(rows: list[tuple]) -> tuple[list[tuple[str, str]], str, dict]:
    engine = _BatchEngine(rows)
    keys = asyncio.run(LovedItemStore(engine).keys_for_resolution(_USER, _RESOLUTION))  # type: ignore[arg-type]
    assert len(engine.executed) == 1
    sql, params = engine.executed[0]
    return keys, sql, params


def test_keys_for_resolution_returns_key_pairs_and_binds_user_and_resolution() -> None:
    keys, _, params = _keys_for_resolution([("a1", "t1"), ("a2", "t2")])
    assert keys == [("a1", "t1"), ("a2", "t2")]
    assert params == {"user_id": _USER, "resolution_id": _RESOLUTION}
    assert _keys_for_resolution([])[0] == []


def test_keys_for_resolution_filters_by_user_and_by_resolution_and_only_reads() -> None:
    _, sql, _ = _keys_for_resolution([])
    assert "item.user_id = :user_id" in sql
    assert "item.resolution_id = :resolution_id" in sql
    assert sql.strip().startswith("SELECT item.artist_key, item.title_key FROM lastfm_loved_item")


def test_has_reservable_binds_class_and_uses_the_same_eligibility() -> None:
    engine = _BatchEngine([])
    result = asyncio.run(LovedItemStore(engine).has_reservable(ResolutionClass.LOVED_BULK))  # type: ignore[arg-type]
    assert result is True
    sql, params = engine.executed[0]
    assert params == {"resolution_class": "loved_bulk"}
    assert "item.resolution_class = :resolution_class" in sql
    _, batch_sql, _ = _next_batch()
    eligibility = (
        "item.resolution_state = 'pending_resolution' "
        "AND (item.not_before IS NULL OR item.not_before <= now())"
    )
    assert eligibility in sql and eligibility in batch_sql


# --- settle (S4b2) ---------------------------------------------------------------------------------------------

_TRACK = uuid.UUID("33333333-3333-3333-3333-333333333333")
_CASE = uuid.UUID("44444444-4444-4444-4444-444444444444")
_NOW = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)
_ITEM = LovedItem(_USER, "ak", "tk", "Artist", "Title", _LOVED_AT, 2, ResolutionClass.LOVED_BULK)
_OWN_WHERE = (
    "WHERE user_id = :user_id AND artist_key = :artist_key AND title_key = :title_key "
    "AND resolution_state = 'pending_resolution'"
)


class _SettleResult:
    def __init__(self, rowcount: int, scalar: object) -> None:
        self.rowcount = rowcount
        self._scalar = scalar

    def scalar(self):
        return self._scalar


class _SettleConnection:
    def __init__(self, executed: list[tuple[str, dict]], rowcount: int, failures: int | None) -> None:
        self._executed = executed
        self._rowcount = rowcount
        self._failures = failures

    async def execute(self, statement, params=None):
        self._executed.append((str(statement), dict(params or {})))
        return _SettleResult(self._rowcount, self._failures)


class _SettleEngine(_Engine):
    def __init__(self, rowcount: int = 1, failures: int | None = 0) -> None:
        super().__init__()
        self._rowcount = rowcount
        self._failures = failures

    @asynccontextmanager
    async def begin(self):
        yield _SettleConnection(self.executed, self._rowcount, self._failures)


def _settle(outcome, *, rowcount: int = 1, failures: int | None = 0):
    engine = _SettleEngine(rowcount, failures)
    done = asyncio.run(
        LovedItemStore(engine).settle(_ITEM, outcome, now=_NOW, jitter=0.0)  # type: ignore[arg-type]
    )
    return done, engine.executed


def _kind(kind, **fields):
    return LovedOutcome(kind, **fields)


def test_settle_resolved_own_case_keeps_the_resolution_id() -> None:
    outcome = _kind(LovedOutcomeKind.RESOLVED, track_id=_TRACK, resolution_id=_CASE, own_case=True)
    done, executed = _settle(outcome)
    assert done is True
    sql, params = executed[0]
    assert "SET resolution_state = 'resolved', track_id = :track_id, resolution_id = :resolution_id" in sql
    assert params == {
        "user_id": _USER, "artist_key": "ak", "title_key": "tk", "track_id": _TRACK, "resolution_id": _CASE
    }


def test_settle_resolved_not_own_case_writes_null_resolution_id() -> None:
    outcome = _kind(LovedOutcomeKind.RESOLVED, track_id=_TRACK, resolution_id=_CASE, own_case=False)
    _, executed = _settle(outcome)
    assert executed[0][1]["resolution_id"] is None
    assert executed[0][1]["track_id"] == _TRACK


def test_settle_needs_pick_and_no_match_sql() -> None:
    _, executed = _settle(_kind(LovedOutcomeKind.NEEDS_PICK, resolution_id=_CASE))
    assert "SET resolution_state = 'needs_pick', resolution_id = :resolution_id" in executed[0][0]
    assert executed[0][1]["resolution_id"] == _CASE
    _, executed = _settle(_kind(LovedOutcomeKind.NO_MATCH))
    assert "SET resolution_state = 'no_match'," in executed[0][0]
    assert "resolution_id" not in executed[0][1]


def test_settle_leaving_pending_clears_counter_and_wait_and_stamps_updated_at() -> None:
    for outcome in (
        _kind(LovedOutcomeKind.RESOLVED, track_id=_TRACK),
        _kind(LovedOutcomeKind.NEEDS_PICK, resolution_id=_CASE),
        _kind(LovedOutcomeKind.NO_MATCH),
    ):
        _, executed = _settle(outcome)
        assert "transient_failures = 0, not_before = NULL, updated_at = now()" in executed[0][0]


def test_settle_every_update_is_scoped_to_user_keys_and_pending_state() -> None:
    outcomes = [
        (_kind(LovedOutcomeKind.RESOLVED, track_id=_TRACK), 0),
        (_kind(LovedOutcomeKind.NEEDS_PICK, resolution_id=_CASE), 0),
        (_kind(LovedOutcomeKind.NO_MATCH), 0),
        (_kind(LovedOutcomeKind.TRANSIENT), 0),
        (_kind(LovedOutcomeKind.TRANSIENT), 4),
        (_kind(LovedOutcomeKind.WAIT, until=_NOW), 0),
    ]
    for outcome, failures in outcomes:
        _, executed = _settle(outcome, failures=failures)
        item_statements = [(s, p) for s, p in executed if "lastfm_loved_item" in s]
        assert item_statements
        for sql, params in item_statements:
            assert _OWN_WHERE in sql
            assert (params["user_id"], params["artist_key"], params["title_key"]) == (_USER, "ak", "tk")


def test_settle_transient_below_limit_counts_attempt_and_sets_backoff() -> None:
    done, executed = _settle(_kind(LovedOutcomeKind.TRANSIENT), failures=1)
    assert done is True
    lock_sql, _ = executed[0]
    assert lock_sql.endswith("FOR UPDATE") and "SELECT transient_failures" in lock_sql
    sql, params = executed[1]
    assert "SET transient_failures = :transient_failures, not_before = :not_before, updated_at = now()" in sql
    assert "resolution_state =" not in sql.split(" WHERE ")[0]
    assert params["transient_failures"] == 2
    assert params["not_before"] > _NOW


def test_settle_transient_at_limit_fails_the_item_and_stamps_updated_at() -> None:
    done, executed = _settle(_kind(LovedOutcomeKind.TRANSIENT), failures=4)
    assert done is True
    sql, params = executed[1]
    assert "SET resolution_state = 'failed', transient_failures = 0, not_before = NULL, updated_at = now()" in sql
    assert "not_before" not in params and "transient_failures" not in params


def test_settle_wait_with_date_only_sets_not_before() -> None:
    until = datetime(2026, 11, 5, tzinfo=timezone.utc)
    done, executed = _settle(_kind(LovedOutcomeKind.WAIT, until=until))
    assert done is True
    sql, params = executed[0]
    assert "SET not_before = :not_before, updated_at = now() WHERE" in sql
    assert params["not_before"] == until
    # Sigue pendiente y no gastó nada: sin sello en la fila de sync.
    assert len(executed) == 1


def test_settle_every_exit_from_pending_clears_awaiting_duration() -> None:
    for outcome, failures in (
        (_kind(LovedOutcomeKind.RESOLVED, track_id=_TRACK), 0),
        (_kind(LovedOutcomeKind.NEEDS_PICK, resolution_id=_CASE), 0),
        (_kind(LovedOutcomeKind.NO_MATCH), 0),
        (_kind(LovedOutcomeKind.TRANSIENT), 4),
    ):
        _, executed = _settle(outcome, failures=failures)
        update_sql = next(sql for sql, _ in executed if sql.startswith("UPDATE lastfm_loved_item "))
        assert "awaiting_duration_since = NULL" in update_sql


def test_settle_wait_for_duration_marks_the_start_without_overwriting_it() -> None:
    until = datetime(2026, 11, 5, tzinfo=timezone.utc)
    done, executed = _settle(_kind(LovedOutcomeKind.WAIT, until=until, awaiting_duration=True))
    assert done is True
    sql, params = executed[0]
    assert "awaiting_duration_since = COALESCE(awaiting_duration_since, now())" in sql
    assert "not_before = :not_before" in sql
    assert params["not_before"] == until
    assert len(executed) == 1


def test_settle_plain_wait_and_transient_retry_do_not_touch_awaiting_duration() -> None:
    until = datetime(2026, 11, 5, tzinfo=timezone.utc)
    _, executed = _settle(_kind(LovedOutcomeKind.WAIT, until=until))
    assert "awaiting_duration_since" not in executed[0][0]
    _, executed = _settle(_kind(LovedOutcomeKind.TRANSIENT), failures=1)
    assert all("awaiting_duration_since" not in sql for sql, _ in executed)


def test_settle_outcomes_that_do_not_count_write_nothing() -> None:
    for outcome in (
        _kind(LovedOutcomeKind.RATE_LIMITED),
        _kind(LovedOutcomeKind.NO_BUDGET),
        _kind(LovedOutcomeKind.SPACING, wait_seconds=3.0),
        _kind(LovedOutcomeKind.WAIT),
    ):
        done, executed = _settle(outcome)
        assert done is False
        assert executed == []


def test_settle_stamps_last_resolution_only_for_the_four_deciding_kinds() -> None:
    stamped = (
        _kind(LovedOutcomeKind.RESOLVED, track_id=_TRACK),
        _kind(LovedOutcomeKind.NEEDS_PICK, resolution_id=_CASE),
        _kind(LovedOutcomeKind.NO_MATCH),
        _kind(LovedOutcomeKind.TRANSIENT),
    )
    for outcome in stamped:
        _, executed = _settle(outcome)
        sql, params = executed[-1]
        assert sql == (
            "UPDATE lastfm_loved_sync SET last_resolution_at = now(), updated_at = now() WHERE user_id = :user_id"
        )
        assert params == {"user_id": _USER}
    for outcome in (_kind(LovedOutcomeKind.WAIT, until=_NOW), _kind(LovedOutcomeKind.RATE_LIMITED)):
        _, executed = _settle(outcome)
        assert all("lastfm_loved_sync" not in sql for sql, _ in executed)


def test_settle_does_not_stamp_sync_when_the_item_row_did_not_match() -> None:
    for outcome in (_kind(LovedOutcomeKind.NO_MATCH), _kind(LovedOutcomeKind.NEEDS_PICK, resolution_id=_CASE)):
        done, executed = _settle(outcome, rowcount=0)
        assert done is False
        assert len(executed) == 1
    done, executed = _settle(_kind(LovedOutcomeKind.TRANSIENT), failures=None)
    assert done is False
    assert len(executed) == 1  # solo el SELECT ... FOR UPDATE: el ítem ya no está pendiente


def _reconcile() -> tuple[tuple[int, int], list[tuple[str, dict]]]:
    engine = _Engine()
    counts = asyncio.run(LovedItemStore(engine).reconcile_removed_locally(_USER))  # type: ignore[arg-type]
    return counts, engine.executed


def test_reconcile_runs_mark_then_unmark_in_one_transaction() -> None:
    counts, executed = _reconcile()
    assert counts == (3, 3)
    assert len(executed) == 2
    assert "SET removed_locally_at = now()" in executed[0][0]
    assert "SET removed_locally_at = NULL" in executed[1][0]
    assert all(params == {"user_id": _USER} for _, params in executed)


def test_reconcile_scopes_item_and_track_like_to_the_user_in_both_statements() -> None:
    _, executed = _reconcile()
    for sql, _ in executed:
        assert "item.user_id = :user_id" in sql
        assert "liked.user_id = :user_id" in sql
        assert "liked.track_id = item.track_id" in sql


def test_reconcile_mark_only_touches_applied_unmarked_items_without_a_like() -> None:
    _, executed = _reconcile()
    sql = executed[0][0]
    assert "item.like_outcome IS NOT NULL" in sql
    assert "item.removed_locally_at IS NULL" in sql
    assert "AND NOT EXISTS (SELECT 1 FROM track_like liked" in sql


def test_reconcile_unmark_only_touches_marked_items_with_a_like() -> None:
    _, executed = _reconcile()
    sql = executed[1][0]
    assert "item.removed_locally_at IS NOT NULL" in sql
    assert "AND EXISTS (SELECT 1 FROM track_like liked" in sql
    assert "NOT EXISTS" not in sql


def test_reconcile_ignores_signals_and_leaves_updated_at_alone() -> None:
    _, executed = _reconcile()
    for sql, _ in executed:
        assert "personalization_signal" not in sql
        assert "updated_at" not in sql
