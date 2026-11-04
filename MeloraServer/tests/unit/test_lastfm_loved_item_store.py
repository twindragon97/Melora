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
from melora.personalization.ytm_budget_store import ResolutionClass

_USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
# Columnas de `personalization_signal` que el rol `api` puede leer (GRANT de la 0048).
_GRANTED = {"user_id", "kind", "artist_key", "title_key", "artist_name", "title", "event_at", "normalizer_version"}


class _Result:
    rowcount = 3

    def all(self):
        return [(_USER,)]


class _Connection:
    def __init__(self, executed: list[tuple[str, dict]]) -> None:
        self._executed = executed

    async def execute(self, statement, params=None):
        self._executed.append((str(statement), dict(params or {})))
        return _Result()


class _Engine:
    def __init__(self) -> None:
        self.executed: list[tuple[str, dict]] = []

    @asynccontextmanager
    async def begin(self):
        yield _Connection(self.executed)

    connect = begin


def _seed() -> tuple[int, list[tuple[str, dict]]]:
    engine = _Engine()
    inserted = asyncio.run(LovedItemStore(engine).seed_user(_USER))  # type: ignore[arg-type]
    return inserted, engine.executed


def test_seed_returns_inserted_count_in_one_transaction() -> None:
    inserted, executed = _seed()
    assert inserted == 3
    assert [sql.split(" (")[0] for sql, _ in executed] == [
        "INSERT INTO lastfm_loved_sync",
        "INSERT INTO lastfm_loved_item",
    ]


def test_every_seed_statement_is_scoped_to_the_user() -> None:
    _, executed = _seed()
    for _, params in executed:
        assert params["user_id"] == _USER
    sync_sql, item_sql = executed[0][0], executed[1][0]
    assert "VALUES (:user_id)" in sync_sql
    # Lectura de la instantánea y consulta de la fila de sync: ambas filtran por usuario.
    assert "signal.user_id = :user_id AND signal.kind = 'loved'" in item_sql
    assert "sync.user_id = :user_id" in item_sql
    assert "ON CONFLICT (user_id, artist_key, title_key) DO NOTHING" in item_sql


def test_class_is_bulk_until_initial_load_completed() -> None:
    _, executed = _seed()
    item_sql, params = executed[1]
    assert "sync.initial_completed_at IS NULL) THEN :bulk_class ELSE :incremental_class" in item_sql
    assert params["bulk_class"] == ResolutionClass.LOVED_BULK.value
    assert params["incremental_class"] == ResolutionClass.LOVED_INCREMENTAL.value


def test_only_granted_columns_are_read_from_the_snapshot() -> None:
    _, executed = _seed()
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
    assert "resolved'" not in sql.replace("pending_resolution'", "").replace("'pending_resolution", "")
    assert params["dismissed_state"] == "dismissed"
    assert params["expired_state"] == "expired"
    assert "resolution.state IN (:dismissed_state, :expired_state)" in sql


def test_cleanup_treats_null_resolution_id_as_closed_case() -> None:
    _, sql, _ = _run("remove_unloved_without_like")
    assert "item.resolution_state = 'needs_pick' AND (item.resolution_id IS NULL OR EXISTS" in sql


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
    row = (_USER, "ak", "tk", "Artist", "Title", _LOVED_AT, 2, "loved_bulk")
    items, _, _ = _next_batch([row])
    assert items == [LovedItem(_USER, "ak", "tk", "Artist", "Title", _LOVED_AT, 2, ResolutionClass.LOVED_BULK)]
    assert items[0].resolution_class is ResolutionClass.LOVED_BULK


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
