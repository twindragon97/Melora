"""La clave 9 como lock de sesión (`try_hold_bulk_drainer_lock`), sin base real.

Mismas garantías que la clave 6: se suelta en un `finally` y, si soltarla
falla, la conexión se invalida para no devolver al pool una conexión con la 9.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from melora.data.advisory_lock import try_hold_bulk_drainer_lock


class _FakeResult:
    def __init__(self, value: bool) -> None:
        self._value = value

    def scalar_one(self) -> bool:
        return self._value


class _FakeConnection:
    def __init__(
        self,
        *,
        acquired: bool,
        unlock_fails: bool = False,
        unlock_error: BaseException | None = None,
        acquire_error: BaseException | None = None,
    ) -> None:
        self._acquired = acquired
        self._unlock_fails = unlock_fails
        self._unlock_error = unlock_error
        self._acquire_error = acquire_error
        self.statements: list[str] = []
        self.options: dict[str, Any] = {}
        self.invalidated = False

    async def execution_options(self, **options: Any) -> "_FakeConnection":
        self.options.update(options)
        return self

    async def execute(self, statement: Any, _params: Any = None) -> _FakeResult:
        sql = str(statement)
        self.statements.append(sql)
        if "pg_advisory_unlock" in sql and self._unlock_error is not None:
            raise self._unlock_error
        if "pg_try_advisory_lock" in sql and self._acquire_error is not None:
            raise self._acquire_error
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


async def test_takes_a_session_lock_in_autocommit_and_hands_the_connection_over() -> None:
    connection = _FakeConnection(acquired=True)
    async with try_hold_bulk_drainer_lock(_FakeEngine(connection)) as held:  # type: ignore[arg-type]
        assert held is connection
    assert "pg_try_advisory_lock" in connection.statements[0]
    assert "xact" not in connection.statements[0]
    assert connection.options == {"isolation_level": "AUTOCOMMIT"}
    assert "pg_advisory_unlock" in connection.statements[-1]
    assert connection.invalidated is False


async def test_unlocks_in_finally_when_the_turn_raises() -> None:
    connection = _FakeConnection(acquired=True)
    with pytest.raises(RuntimeError, match="turno"):
        async with try_hold_bulk_drainer_lock(_FakeEngine(connection)):  # type: ignore[arg-type]
            raise RuntimeError("turno")
    assert any("pg_advisory_unlock" in sql for sql in connection.statements)


async def test_a_failing_unlock_invalidates_the_connection() -> None:
    connection = _FakeConnection(acquired=True, unlock_fails=True)
    async with try_hold_bulk_drainer_lock(_FakeEngine(connection)):  # type: ignore[arg-type]
        pass
    assert connection.invalidated is True


async def test_a_cancellation_during_unlock_invalidates_the_connection_and_propagates() -> None:
    connection = _FakeConnection(acquired=True, unlock_error=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        async with try_hold_bulk_drainer_lock(_FakeEngine(connection)):  # type: ignore[arg-type]
            pass
    assert connection.invalidated is True


async def test_a_cancellation_while_acquiring_invalidates_the_connection() -> None:
    connection = _FakeConnection(acquired=True, acquire_error=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        async with try_hold_bulk_drainer_lock(_FakeEngine(connection)):  # type: ignore[arg-type]
            pass
    assert connection.invalidated is True


async def test_lock_held_by_another_gives_none_and_is_not_unlocked() -> None:
    connection = _FakeConnection(acquired=False)
    async with try_hold_bulk_drainer_lock(_FakeEngine(connection)) as held:  # type: ignore[arg-type]
        assert held is None
    assert not any("pg_advisory_unlock" in sql for sql in connection.statements)
