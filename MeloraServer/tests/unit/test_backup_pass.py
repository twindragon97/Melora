"""La pasada de copia bajo la clave 15 (`try_hold_backup_pass_lock` y `run_backup_pass`), sin base real."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from melora.backup.backup_pass import BackupPassStatus, run_backup_pass
from melora.data.advisory_lock import BACKUP_PASS_LOCK_CLASSID, try_hold_backup_pass_lock


class _FakeResult:
    def __init__(self, value: bool) -> None:
        self._value = value

    def scalar_one(self) -> bool:
        return self._value


class _FakeConnection:
    def __init__(self, *, acquired: bool, unlock_fails: bool = False) -> None:
        self._acquired = acquired
        self._unlock_fails = unlock_fails
        self.statements: list[str] = []
        self.params: list[Any] = []
        self.options: dict[str, Any] = {}
        self.invalidated = False

    async def execution_options(self, **options: Any) -> "_FakeConnection":
        self.options.update(options)
        return self

    async def execute(self, statement: Any, params: Any = None) -> _FakeResult:
        sql = str(statement)
        self.statements.append(sql)
        self.params.append(params)
        if "pg_advisory_unlock" in sql and self._unlock_fails:
            raise RuntimeError("conexion rota")
        return _FakeResult(self._acquired)

    async def invalidate(self) -> None:
        self.invalidated = True

    async def __aenter__(self) -> "_FakeConnection":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeEngine:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    def connect(self) -> _FakeConnection:
        return self._connection


class _Backup:
    """Doble de `create_database_backup`: cuenta llamadas y puede fallar."""

    def __init__(self, *, error: BaseException | None = None) -> None:
        self.calls = 0
        self._error = error
        self.result = object()

    async def __call__(self, settings: object, keyring: object, **_options: Any) -> Any:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return self.result


async def _run(connection: _FakeConnection, backup: _Backup) -> Any:
    return await run_backup_pass(
        _FakeEngine(connection),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        create_backup=backup,
    )


async def test_the_lock_is_session_level_in_autocommit_with_key_15() -> None:
    connection = _FakeConnection(acquired=True)
    async with try_hold_backup_pass_lock(_FakeEngine(connection)) as held:  # type: ignore[arg-type]
        assert held is connection
    assert "pg_try_advisory_lock" in connection.statements[0]
    assert "xact" not in connection.statements[0]
    assert connection.params[0]["classid"] == BACKUP_PASS_LOCK_CLASSID == 15
    assert connection.options == {"isolation_level": "AUTOCOMMIT"}
    assert "pg_advisory_unlock" in connection.statements[-1]


async def test_busy_lock_skips_the_backup_and_says_so() -> None:
    connection = _FakeConnection(acquired=False)
    backup = _Backup()
    outcome = await _run(connection, backup)
    assert outcome.status is BackupPassStatus.SKIPPED_LOCK_BUSY
    assert backup.calls == 0
    assert outcome.backup is None and outcome.error is None
    assert not any("pg_advisory_unlock" in sql for sql in connection.statements)


async def test_free_lock_runs_the_backup_once_and_releases() -> None:
    connection = _FakeConnection(acquired=True)
    backup = _Backup()
    outcome = await _run(connection, backup)
    assert outcome.status is BackupPassStatus.DONE
    assert outcome.backup is backup.result
    assert backup.calls == 1
    assert "pg_advisory_unlock" in connection.statements[-1]


async def test_a_failing_backup_is_a_value_and_releases_the_lock() -> None:
    connection = _FakeConnection(acquired=True)
    boom = OSError("disco lleno")
    outcome = await _run(connection, _Backup(error=boom))
    assert outcome.status is BackupPassStatus.FAILED
    assert outcome.error is boom
    assert any("pg_advisory_unlock" in sql for sql in connection.statements)
    assert connection.invalidated is False


async def test_a_failing_unlock_invalidates_the_connection() -> None:
    connection = _FakeConnection(acquired=True, unlock_fails=True)
    outcome = await _run(connection, _Backup())
    assert outcome.status is BackupPassStatus.DONE
    assert connection.invalidated is True


async def test_cancellation_propagates_and_releases_the_lock() -> None:
    connection = _FakeConnection(acquired=True)
    with pytest.raises(asyncio.CancelledError):
        await _run(connection, _Backup(error=asyncio.CancelledError()))
    assert any("pg_advisory_unlock" in sql for sql in connection.statements)
