"""`materialize_search_result` toma la clave 5 del usuario antes de contar el tope (R1b-H2)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from melora.catalog import search_result_materialization as module
from melora.platform.errors import DatabaseUnavailableError


class _Begin:
    def __init__(self, connection: object) -> None:
        self._connection = connection

    async def __aenter__(self) -> object:
        return self._connection

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _Engine:
    def __init__(self, connection: object) -> None:
        self._connection = connection

    def begin(self) -> _Begin:
        return _Begin(self._connection)


def _rig(monkeypatch: pytest.MonkeyPatch, events: list[str], *, lock_error: Exception | None):
    connection = object()

    async def prepare(
        engine: Any, provider: Any, details: Any, *, artwork_store: Any = None
    ) -> object:
        events.append("prepare")
        return object()

    async def lock(conn: object, *, user_id: uuid.UUID) -> None:
        assert conn is connection
        events.append("lock_key_5")
        if lock_error is not None:
            raise lock_error

    async def materialize(conn: object, plan: object, **kwargs: Any) -> str:
        assert conn is connection
        events.append("materialize")
        return "done"

    monkeypatch.setattr(module, "prepare_materialization_plan", prepare)
    monkeypatch.setattr(module, "materialize_planned_on", materialize)
    monkeypatch.setattr(module, "store", SimpleNamespace(lock_active_request_quota=lock))
    return _Engine(connection)


async def _click(engine: _Engine) -> object:
    return await module.materialize_search_result(
        engine,  # type: ignore[arg-type]
        user_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        details=object(),  # type: ignore[arg-type]
        cap=10,
        provider=object(),  # type: ignore[arg-type]
    )


async def test_la_clave_5_se_toma_antes_de_contar_el_tope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    engine = _rig(monkeypatch, events, lock_error=None)

    assert await _click(engine) == "done"

    assert events == ["prepare", "lock_key_5", "materialize"]


async def test_lock_timeout_de_la_clave_5_sale_como_database_unavailable_sin_escribir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    engine = _rig(monkeypatch, events, lock_error=DatabaseUnavailableError("lock_timeout"))

    with pytest.raises(DatabaseUnavailableError):
        await _click(engine)

    assert "materialize" not in events
