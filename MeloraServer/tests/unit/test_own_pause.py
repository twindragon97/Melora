"""Pausa propia (M15 S7a1), sin base real: el servicio con el SQL sustituido por dobles."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from melora.acquisition import own_pause as module
from melora.acquisition import store
from melora.acquisition.own_pause import OwnPauseService, PauseResult


class _Tx:
    def __init__(self, connection: Any, log: list[str]) -> None:
        self._connection = connection
        self._log = log

    async def __aenter__(self) -> Any:
        return self._connection

    async def __aexit__(self, *args: object) -> bool:
        self._log.append("exit")
        return False


class _Engine:
    def __init__(self, connection: Any, log: list[str]) -> None:
        self._connection = connection
        self._log = log

    def begin(self) -> _Tx:
        return _Tx(self._connection, self._log)

    def connect(self) -> _Tx:
        return _Tx(self._connection, self._log)


class _World:
    """`paused_reads` son las lecturas sucesivas de `paused_at IS NOT NULL`."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, paused_reads: list[bool | None]) -> None:
        self.user_id = uuid.uuid4()
        self.log: list[str] = []
        self.moves: list[tuple[str, str]] = []
        reads = iter(paused_reads)

        async def execute(statement: Any, params: Any = None) -> None:
            self.log.append("pause_user" if statement is module._PAUSE_USER_SQL else "resume_user")

        async def lock_key(*args: Any, **kwargs: Any) -> None:
            self.log.append("lock_key5")

        async def read_is_paused(*args: Any, **kwargs: Any) -> bool | None:
            self.log.append("read_is_paused")
            return next(reads)

        async def move_requesters(*args: Any, **kwargs: Any) -> None:
            self.log.append("move_requesters")
            self.moves.append((kwargs["from_state"], kwargs["to_state"]))

        async def read_version(*args: Any, **kwargs: Any) -> int:
            self.log.append("read_download_version")
            return 9

        self.service = OwnPauseService(
            engine=_Engine(SimpleNamespace(execute=execute), self.log)
        )
        monkeypatch.setattr(store, "lock_active_request_quota", lock_key)
        monkeypatch.setattr(module, "read_is_paused", read_is_paused)
        monkeypatch.setattr(module, "move_requesters", move_requesters)
        monkeypatch.setattr(module, "read_download_version", read_version)


async def test_pause_writes_in_adr_order_and_reads_version_after_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [False, False])

    result = await world.service.pause(user_id=world.user_id)

    assert result == PauseResult(paused_by_you=True, version=9, wrote=True)
    assert world.moves == [("active", "paused")]
    writes = [e for e in world.log if e in {"lock_key5", "move_requesters", "pause_user", "exit"}]
    writes = writes[:4]
    assert writes == ["lock_key5", "move_requesters", "pause_user", "exit"]
    assert world.log.index("exit") < world.log.index("read_download_version")


async def test_pause_when_already_paused_takes_no_key_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [True])

    result = await world.service.pause(user_id=world.user_id)

    assert result == PauseResult(paused_by_you=True, version=9, wrote=False)
    assert not {"lock_key5", "move_requesters", "pause_user"} & set(world.log)


async def test_resume_is_symmetric(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, [True, True])

    result = await world.service.resume(user_id=world.user_id)

    assert result == PauseResult(paused_by_you=False, version=9, wrote=True)
    assert world.moves == [("paused", "active")]
    writes = [e for e in world.log if e in {"lock_key5", "move_requesters", "resume_user"}]
    assert writes == ["lock_key5", "move_requesters", "resume_user"]


async def test_resume_without_pause_takes_no_key_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [False])

    result = await world.service.resume(user_id=world.user_id)

    assert result == PauseResult(paused_by_you=False, version=9, wrote=False)
    assert not {"lock_key5", "move_requesters", "resume_user"} & set(world.log)


async def test_state_changed_by_a_concurrent_request_is_rechecked_under_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch, [False, True])

    result = await world.service.pause(user_id=world.user_id)

    assert result.wrote is False
    assert "move_requesters" not in world.log


async def test_user_without_scheduler_row_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, [None])

    result = await world.service.pause(user_id=world.user_id)

    assert result.wrote is False
    assert "lock_key5" not in world.log
