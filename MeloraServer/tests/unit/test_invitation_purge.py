"""Purga de invitaciones terminales viejas (M24a-3 S8b, D-92)."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import melora.worker.invitation_purge as invitation_purge
from melora.worker.invitation_purge import purge_old_terminal_invitations, run_invitation_purge_loop

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


class _Result:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class _FakeConnection:
    def __init__(self, engine: _FakeEngine) -> None:
        self._engine = engine

    async def execute(self, statement, params):
        self._engine.executed.append((str(statement), params))
        if self._engine.error is not None:
            raise self._engine.error
        if str(statement).startswith("DELETE FROM credential_reset"):
            return _Result(self._engine.reset_rowcount)
        return _Result(self._engine.rowcount)


class _FakeEngine:
    def __init__(self, rowcount: int = 0, error: Exception | None = None, reset_rowcount: int = 0) -> None:
        self.rowcount = rowcount
        self.reset_rowcount = reset_rowcount
        self.error = error
        self.executed: list[tuple[str, dict]] = []

    @asynccontextmanager
    async def begin(self):
        yield _FakeConnection(self)


async def test_sql_has_the_three_terminal_branches_and_is_a_single_delete():
    engine = _FakeEngine()

    await purge_old_terminal_invitations(engine, now=lambda: NOW)

    (sql, _), _resets = engine.executed
    assert sql.startswith("DELETE FROM invitation WHERE")
    assert "revoked_at < :cutoff" in sql
    assert "uses >= max_uses AND redeemed_at < :cutoff" in sql
    assert "expires_at < :cutoff" in sql
    assert "LIMIT" not in sql


async def test_cutoff_is_now_minus_thirty_days():
    engine = _FakeEngine()

    await purge_old_terminal_invitations(engine, now=lambda: NOW)

    assert [params for _, params in engine.executed] == [{"cutoff": NOW - timedelta(days=30)}] * 2


async def test_credential_resets_get_their_own_delete_with_the_three_terminal_branches():
    engine = _FakeEngine()

    await purge_old_terminal_invitations(engine, now=lambda: NOW)

    _, (sql, params) = engine.executed
    assert sql.startswith("DELETE FROM credential_reset WHERE")
    assert "used_at < :cutoff" in sql
    assert "revoked_at < :cutoff" in sql
    assert "expires_at < :cutoff" in sql
    assert "AND" not in sql  # sin rama que alcance a un reset vivo
    assert "LIMIT" not in sql
    assert params == {"cutoff": NOW - timedelta(days=30)}


async def test_reset_count_is_logged_without_ids(caplog):
    engine = _FakeEngine(rowcount=0, reset_rowcount=4)

    with caplog.at_level(logging.INFO, logger="melora.worker.invitation_purge"):
        deleted = await purge_old_terminal_invitations(engine, now=lambda: NOW)

    assert deleted == 0
    assert [record.getMessage() for record in caplog.records] == ["credential_reset.purge.deleted count=4"]


async def test_returns_rowcount_and_logs_it_without_ids(caplog):
    engine = _FakeEngine(rowcount=7)

    with caplog.at_level(logging.INFO, logger="melora.worker.invitation_purge"):
        deleted = await purge_old_terminal_invitations(engine, now=lambda: NOW)

    assert deleted == 7
    assert [record.getMessage() for record in caplog.records] == ["invitation.purge.deleted count=7"]


async def test_nothing_deleted_logs_nothing(caplog):
    engine = _FakeEngine(rowcount=0)

    with caplog.at_level(logging.INFO, logger="melora.worker.invitation_purge"):
        deleted = await purge_old_terminal_invitations(engine, now=lambda: NOW)

    assert deleted == 0
    assert caplog.records == []


async def test_loop_logs_a_database_error_and_keeps_running(caplog):
    stop_event = asyncio.Event()
    engine = _FakeEngine(error=RuntimeError("secret-detail"))
    calls = 0

    async def run_pass() -> int:
        nonlocal calls
        calls += 1
        if calls == 2:
            stop_event.set()
        return await purge_old_terminal_invitations(engine)

    with caplog.at_level(logging.ERROR, logger="melora.worker.invitation_purge"):
        await asyncio.wait_for(
            run_invitation_purge_loop(stop_event, run_pass=run_pass, interval_seconds=0.01), timeout=5
        )

    assert calls == 2
    messages = [record.getMessage() for record in caplog.records]
    assert messages == ["invitation.purge_failed (RuntimeError)"] * 2


async def test_loop_does_not_run_when_already_stopped():
    stop_event = asyncio.Event()
    stop_event.set()
    calls = 0

    async def run_pass() -> int:
        nonlocal calls
        calls += 1
        return 0

    await run_invitation_purge_loop(stop_event, run_pass=run_pass, interval_seconds=0.01)

    assert calls == 0


def test_interval_is_daily():
    assert invitation_purge.INVITATION_PURGE_INTERVAL_SECONDS == 24 * 60 * 60


def test_worker_main_runs_the_invitation_purge_loop():
    main_source = Path(invitation_purge.__file__).with_name("main.py").read_text(encoding="utf-8")

    assert "from melora.worker.invitation_purge import" in main_source
    assert "run_invitation_purge_loop(stop_event, run_pass=functools.partial(purge_old_terminal_invitations, engine))" in main_source
