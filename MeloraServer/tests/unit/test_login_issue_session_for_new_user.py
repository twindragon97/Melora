"""`LoginService.issue_session_for_new_user` (M24a-3 S5b): reutiliza la emisión del login, con dobles."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from melora.identity import login as module
from melora.identity.login import LoginCredentials, LoginService
from melora.platform.errors import DatabaseUnavailableError

USER_ID = uuid.UUID(int=7)


class _Hasher:
    def hash_sync(self, password: str) -> str:
        return "decoy"


class _Result:
    def __init__(self, row: dict | None) -> None:
        self._row = row

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict | None:
        return self._row

    def scalars(self) -> "_Result":
        return self

    def all(self) -> list:
        return []


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        yield self

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        if self._engine.down:
            raise OperationalError("SELECT", {}, OSError("caida"))
        self._engine.calls.append((statement, params))
        if statement is module._SELECT_USER_BY_ID_SQL:
            return _Result(self._engine.row)
        return _Result(None)


class _Engine:
    def __init__(self, row: dict | None) -> None:
        self.row = row
        self.down = False
        self.calls: list[tuple[object, dict | None]] = []

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)


def _service(engine: _Engine) -> LoginService:
    return LoginService(
        engine=engine,  # type: ignore[arg-type]
        hasher=_Hasher(),  # type: ignore[arg-type]
        access_token_ttl_seconds=900,
        refresh_token_settings=SimpleNamespace(remembered_ttl_days=90, session_ttl_hours=24),  # type: ignore[arg-type]
        session_absolute_max_days_remembered=180,
    )


def _credentials() -> LoginCredentials:
    return LoginCredentials(
        username="nuevo",
        password="x",
        remember_device=True,
        device_name="Portatil",
        platform="windows",
        device_id="dev-1",
    )


async def test_issues_the_session_for_the_new_user_with_the_device_data() -> None:
    engine = _Engine({"id": USER_ID, "username": "nuevo", "display_name": "Nuevo"})

    result = await _service(engine).issue_session_for_new_user(USER_ID, _credentials())

    assert (result.user.id, result.user.username, result.user.display_name) == (USER_ID, "nuevo", "Nuevo")
    inserts = [p for sql, p in engine.calls if sql is module._INSERT_SESSION_SQL]
    assert len(inserts) == 1
    assert inserts[0]["user_id"] == USER_ID  # type: ignore[index]
    assert inserts[0]["device_id"] == "dev-1"  # type: ignore[index]
    assert inserts[0]["remember_device"] is True  # type: ignore[index]
    assert any(sql is module._INSERT_REFRESH_TOKEN_SQL for sql, _ in engine.calls)


async def test_database_down_is_database_unavailable() -> None:
    engine = _Engine({"id": USER_ID, "username": "nuevo", "display_name": "Nuevo"})
    engine.down = True

    with pytest.raises(DatabaseUnavailableError):
        await _service(engine).issue_session_for_new_user(USER_ID, _credentials())


async def test_missing_user_is_database_unavailable_and_no_session_is_written() -> None:
    engine = _Engine(None)

    with pytest.raises(DatabaseUnavailableError):
        await _service(engine).issue_session_for_new_user(USER_ID, _credentials())

    assert not any(sql is module._INSERT_SESSION_SQL for sql, _ in engine.calls)
