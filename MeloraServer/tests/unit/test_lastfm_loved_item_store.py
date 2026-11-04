"""U de M22b S3a: el SQL de siembra de `lastfm_loved_item`, con un motor de doble.

El SQL real contra `melora_ci` lo cubre la integración (pieza aparte).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from contextlib import asynccontextmanager

from melora.lastfm.loved_item_store import LovedItemStore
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


def test_users_with_loved_snapshot_reads_only_loved_kind() -> None:
    engine = _Engine()
    users = asyncio.run(LovedItemStore(engine).users_with_loved_snapshot())  # type: ignore[arg-type]
    assert users == [_USER]
    sql = engine.executed[0][0]
    assert "SELECT DISTINCT user_id FROM personalization_signal WHERE kind = 'loved'" in sql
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
    assert set(params) == {"user_id"}
