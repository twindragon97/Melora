"""`GET/PUT /me/personalization/settings` sin base: motor doble que registra sentencias.

La integración (permisos reales de `api`, aislamiento entre usuarios, fila de readiness) es otra pieza.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes import personalization_settings as module
from melora.platform.errors import DatabaseUnavailableError, PersonalizationLockTimeoutError

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/personalization/settings"


class _Result:
    def __init__(self, value: object) -> None:
        self._value = value

    def scalar_one_or_none(self) -> object:
        return self._value

    def scalar_one(self) -> object:
        # `current_setting('lock_timeout')` de los cerrojos de personalización.
        return "0"


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        if self._engine.database_down:
            raise DatabaseUnavailableError("down")
        if self._engine.lock_busy and "pg_advisory_xact_lock(" in str(statement):
            raise PersonalizationLockTimeoutError("busy")
        self._engine.calls.append((str(statement), params))
        return _Result(self._engine.stored)


class _Engine:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.stored: bool | None = None
        self.database_down = False
        self.lock_busy = False

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)


def _http(engine: _Engine) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(module.build_personalization_settings_router(engine))  # type: ignore[arg-type]
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_get_without_row_is_true_and_writes_nothing() -> None:
    engine = _Engine()
    async with _http(engine) as http:
        response = await http.get(_PATH)
    assert response.status_code == 200
    assert response.json() == {"use_listening_history": True}
    assert [sql for sql, _ in engine.calls] == [str(module._SELECT)]
    assert engine.calls[0][1] == {"user_id": _USER_ID}


async def test_get_returns_stored_false() -> None:
    engine = _Engine()
    engine.stored = False
    async with _http(engine) as http:
        response = await http.get(_PATH)
    assert response.json() == {"use_listening_history": False}


@pytest.mark.parametrize("value", [True, False])
async def test_put_upserts_for_the_session_user_and_brings_evaluation_forward(value: bool) -> None:
    engine = _Engine()
    async with _http(engine) as http:
        response = await http.put(_PATH, json={"use_listening_history": value})
    assert response.status_code == 200
    assert response.json() == {"use_listening_history": value}
    # Las claves 17 (compartida) y 16 (usuario) van antes de cualquier fila, como en el borrado de cuenta.
    statements = [sql for sql, _ in engine.calls]
    upsert_at = statements.index(str(module._UPSERT))
    gate_at = next(i for i, sql in enumerate(statements) if "pg_advisory_xact_lock_shared" in sql)
    user_lock_at = next(i for i, sql in enumerate(statements) if "pg_advisory_xact_lock(" in sql)
    assert gate_at < user_lock_at < upsert_at
    assert statements[upsert_at:] == [str(module._UPSERT), str(module._BRING_FORWARD)]
    assert engine.calls[upsert_at][1] == {"user_id": _USER_ID, "value": value}
    assert engine.calls[upsert_at + 1][1] == {"user_id": _USER_ID}
    assert "INSERT INTO personalization_readiness" not in statements[upsert_at + 1]


async def test_put_with_busy_user_lock_gives_503_and_writes_nothing() -> None:
    engine = _Engine()
    engine.lock_busy = True
    async with _http(engine) as http:
        response = await http.put(_PATH, json={"use_listening_history": True})
    assert response.status_code == 503
    assert not any("INSERT INTO personalization_settings" in sql for sql, _ in engine.calls)


async def test_put_ignores_a_user_id_in_the_body() -> None:
    engine = _Engine()
    async with _http(engine) as http:
        response = await http.put(_PATH, json={"use_listening_history": True, "user_id": str(uuid.uuid4())})
    assert response.status_code == 422
    assert engine.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"use_listening_history": "true"},
        {"use_listening_history": "false"},
        {"use_listening_history": 1},
        {"use_listening_history": 0},
        {"use_listening_history": None},
    ],
)
async def test_put_rejects_wrong_body_with_422_and_writes_nothing(body: dict) -> None:
    engine = _Engine()
    async with _http(engine) as http:
        response = await http.put(_PATH, json=body)
    assert response.status_code == 422
    assert engine.calls == []


async def test_database_down_gives_503() -> None:
    engine = _Engine()
    engine.database_down = True
    async with _http(engine) as http:
        assert (await http.get(_PATH)).status_code == 503
        assert (await http.put(_PATH, json={"use_listening_history": True})).status_code == 503
