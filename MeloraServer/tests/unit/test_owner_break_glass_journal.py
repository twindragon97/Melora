"""M24a-1a S6: el break-glass escribe `credential_changed` en el diario (sin base, con dobles)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from melora.identity import owner_break_glass as module
from melora.identity.owner_break_glass import NewOwnerPassword, OwnerAccount, reset_owner_password

OWNER_ID = uuid.UUID(int=5)


class FakeConnection:
    def __init__(self, events: list) -> None:
        self._events = events

    def begin(self):
        events = self._events

        @asynccontextmanager
        async def transaction():
            events.append("begin")
            yield
            events.append("commit")

        return transaction()

    async def execute(self, statement, parameters=None):
        sql = str(statement)
        if "FOR UPDATE" in sql:
            return SimpleNamespace(
                one_or_none=lambda: SimpleNamespace(id=OWNER_ID, username="owner", display_name="Owner")
            )
        if "last_run" in sql:
            return SimpleNamespace(one=lambda: SimpleNamespace(consumed_at=None, database_now=None))
        return SimpleNamespace(rowcount=2)


class FakeEngine:
    def __init__(self, events: list) -> None:
        self._events = events

    @asynccontextmanager
    async def connect(self):
        yield FakeConnection(self._events)

    async def dispose(self) -> None:
        self._events.append("dispose")


class FakeHasher:
    def __init__(self, _settings) -> None:
        pass

    async def hash(self, _value: str) -> str:
        return "hash"


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list:
    log: list = []

    async def fake_record(_connection, _entry) -> None:
        log.append("record")

    monkeypatch.setattr(module, "create_async_engine", lambda *_a, **_k: FakeEngine(log))
    monkeypatch.setattr(module, "Argon2PasswordHasher", FakeHasher)
    monkeypatch.setattr(module, "load_password_hashing_settings", lambda: None)
    monkeypatch.setattr(module, "validate_new_owner_password", lambda _p: None)
    monkeypatch.setattr(module, "record", fake_record)
    return log


def _settings() -> SimpleNamespace:
    return SimpleNamespace(owner_database_url="postgresql+asyncpg://fake")


async def _reset() -> None:
    await reset_owner_password(
        _settings(), OwnerAccount(user_id=OWNER_ID, username="owner"), NewOwnerPassword("x")
    )


async def test_stage_va_dentro_de_la_transaccion_y_flush_despues_del_commit(
    events: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_stage(_connection, kind, payload, user_id=None, **_kw) -> int:
        events.append(("stage", kind, dict(payload), user_id))
        return 1

    async def fake_flush(_engine, _journal_file) -> int:
        events.append("flush")
        return 1

    monkeypatch.setattr(module, "stage", fake_stage)
    monkeypatch.setattr(module, "flush", fake_flush)

    await _reset()

    assert events == [
        "begin",
        "record",
        ("stage", "credential_changed", {"via": "break_glass"}, OWNER_ID),
        "commit",
        "flush",
        "dispose",
    ]


async def test_un_fallo_de_flush_no_aborta_el_break_glass(
    events: list, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def fake_stage(*_a, **_k) -> int:
        return 1

    async def failing_flush(_engine, _journal_file) -> int:
        raise PermissionError("/data/instance/journal.jsonl: secreto-de-ruta")

    monkeypatch.setattr(module, "stage", fake_stage)
    monkeypatch.setattr(module, "flush", failing_flush)

    await _reset()  # no lanza: la contraseña ya cambio

    assert "commit" in events
    assert "PermissionError" in caplog.text
    assert "secreto-de-ruta" not in caplog.text


async def test_un_fallo_de_stage_deshace_el_break_glass(
    events: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_stage(*_a, **_k) -> int:
        raise ValueError("kind desconocido")

    async def fake_flush(_engine, _journal_file) -> int:
        events.append("flush")
        return 0

    monkeypatch.setattr(module, "stage", failing_stage)
    monkeypatch.setattr(module, "flush", fake_flush)

    with pytest.raises(ValueError):
        await _reset()

    assert "commit" not in events
    assert "flush" not in events
