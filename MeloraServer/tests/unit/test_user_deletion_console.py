"""`delete_user` de la consola: orden de lectura y cerrojos, y el cambio de `id` entre medias."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from melora.identity import user_deletion as module
from melora.identity.permissions import Role
from melora.identity.user_deletion import UserDeletionError

_FIRST_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
_OTHER_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")


class _Result:
    def __init__(self, value) -> None:
        self._value = value

    def scalar_one_or_none(self):
        return self._value

    def one_or_none(self):
        return self._value


class _Connection:
    def __init__(self, events: list[str], locked_id: uuid.UUID) -> None:
        self._events = events
        self._locked_id = locked_id

    @asynccontextmanager
    async def begin(self):
        yield

    async def execute(self, statement, params=None):
        if statement is module._SELECT_USER_ID_SQL:
            self._events.append("read_id_unlocked")
            return _Result(_FIRST_ID)
        assert statement is module._SELECT_USER_SQL
        self._events.append("select_for_update")
        return _Result(
            SimpleNamespace(id=self._locked_id, display_name="Ana", role=Role.ADMIN.value, status="active")
        )


class _Engine:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    @asynccontextmanager
    async def connect(self):
        yield self._connection

    async def dispose(self) -> None:
        return None


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    recorded: list[str] = []

    async def gate(connection, *, exclusive):
        recorded.append(f"gate_17_exclusive={exclusive}")

    async def user_lock(connection, user_id):
        recorded.append(f"lock_16_{user_id}")

    async def delete_in_transaction(connection, **kwargs):
        recorded.append("delete")
        return "deleted"

    async def no_op(*args, **kwargs):
        return None

    monkeypatch.setattr(module, "acquire_personalization_instance_gate", gate)
    monkeypatch.setattr(module, "acquire_personalization_user_lock", user_lock)
    monkeypatch.setattr(module, "delete_user_in_transaction", delete_in_transaction)
    monkeypatch.setattr(module, "notify_sessions_revoked", no_op)
    monkeypatch.setattr(module, "_flush_journal_after_commit", no_op)
    monkeypatch.setattr(module, "LIVE_SESSIONS_SQL", "live_sessions")
    return recorded


def _use_engine(monkeypatch: pytest.MonkeyPatch, connection: _Connection) -> None:
    monkeypatch.setattr(module, "create_async_engine", lambda *args, **kwargs: _Engine(connection))
    # `execute` de la conexión doble sólo conoce las dos lecturas del usuario; el resto de sentencias
    # (sesiones vivas) se resuelven aquí.
    original_execute = connection.execute

    async def execute(statement, params=None):
        if statement == "live_sessions":
            return SimpleNamespace(mappings=lambda: [])
        return await original_execute(statement, params)

    connection.execute = execute  # type: ignore[method-assign]


async def test_lee_el_id_sin_cerrojo_toma_17_y_16_y_despues_bloquea_la_fila(
    monkeypatch: pytest.MonkeyPatch, events: list[str]
) -> None:
    _use_engine(monkeypatch, _Connection(events, _FIRST_ID))
    settings = SimpleNamespace(owner_database_url="postgresql+asyncpg://x")

    deleted = await module.delete_user(settings, None, "ana")  # type: ignore[arg-type]

    assert deleted == "deleted"
    assert events == [
        "read_id_unlocked",
        "gate_17_exclusive=False",
        f"lock_16_{_FIRST_ID}",
        "select_for_update",
        "delete",
    ]


async def test_si_el_id_cambia_entre_la_lectura_y_el_bloqueo_falla_con_error_claro_y_no_borra(
    monkeypatch: pytest.MonkeyPatch, events: list[str]
) -> None:
    _use_engine(monkeypatch, _Connection(events, _OTHER_ID))
    settings = SimpleNamespace(owner_database_url="postgresql+asyncpg://x")

    with pytest.raises(UserDeletionError, match="cambió mientras se preparaba"):
        await module.delete_user(settings, None, "ana")  # type: ignore[arg-type]

    assert "delete" not in events
