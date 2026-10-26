"""Colapso por hash de carátulas (m27-artwork §1.5, S5b), sin base real.

La conexión es un doble que **simula** cada sentencia del colapso sobre un diccionario de
filas, despachando por identidad de la sentencia. Comprueba el orden de las sentencias y su
efecto lógico; que `FOR UPDATE` bloquee de verdad y que el SQL sea válido lo comprueba T1
contra PostgreSQL.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

import pytest

from melora.media import artwork_fetch_store as store_module
from melora.media.artwork_fetch_store import ArtworkFetchStore
from melora.platform import config

_S = store_module


class _Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def first(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[tuple[Any, ...]]:
        return self._rows


class _World:
    """Filas de `artwork` y `artwork_source`, más el registro de lo ejecutado."""

    def __init__(self) -> None:
        self.merged_into: dict[uuid.UUID, uuid.UUID | None] = {}
        self.persistence: dict[uuid.UUID, str] = {}
        self.source_owner: dict[str, uuid.UUID] = {}
        self.executed: list[Any] = []
        self.notified: list[list[uuid.UUID]] = []

    def add(self, persistence: str = "temporary_ttl", merged_into: uuid.UUID | None = None) -> uuid.UUID:
        row_id = uuid.uuid4()
        self.merged_into[row_id] = merged_into
        self.persistence[row_id] = persistence
        return row_id


class _Connection:
    def __init__(self, world: _World) -> None:
        self._world = world

    async def execute(self, statement: Any, parameters: dict[str, Any]) -> _Result:
        world = self._world
        world.executed.append(statement)
        survivor = parameters["survivor_id"]
        loser = parameters.get("loser_id")
        if statement is _S._LOCK_SURVIVOR_SQL:
            if survivor not in world.merged_into:
                return _Result([])
            return _Result([(world.merged_into[survivor],)])
        if statement is _S._MERGE_LOSER_SQL:
            if world.merged_into[loser] is not None:
                return _Result([])
            world.merged_into[loser] = survivor
            return _Result([(world.persistence[loser],)])
        if statement is _S._REPOINT_SOURCES_SQL:
            for url, owner in world.source_owner.items():
                if owner == loser:
                    world.source_owner[url] = survivor
            return _Result([])
        if statement is _S._COMPRESS_ALIASES_SQL:
            moved = [row for row, target in world.merged_into.items() if target == loser]
            for row in moved:
                world.merged_into[row] = survivor
            return _Result([(row,) for row in moved])
        if statement is _S._PROMOTE_SURVIVOR_SQL:
            world.persistence[survivor] = "persistent"
            return _Result([])
        raise AssertionError(f"sentencia inesperada: {statement}")


class _Transaction:
    def __init__(self, world: _World) -> None:
        self._connection = _Connection(world)

    async def __aenter__(self) -> _Connection:
        return self._connection

    async def __aexit__(self, *exc_info: object) -> bool:
        return False


class _Engine:
    def __init__(self, world: _World) -> None:
        self._world = world

    def begin(self) -> _Transaction:
        return _Transaction(self._world)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    state = _World()

    async def record_notification(connection: Any, artwork_ids: list[uuid.UUID]) -> None:
        state.notified.append(list(artwork_ids))

    monkeypatch.setattr(store_module, "notify_artwork_changed", record_notification)
    return state


def _store(world: _World) -> ArtworkFetchStore:
    return ArtworkFetchStore(_Engine(world))  # type: ignore[arg-type]


class TestCollapse:
    async def test_the_loser_becomes_an_alias_and_is_not_deleted(self, world: _World) -> None:
        survivor, loser = world.add(), world.add()

        assert await _store(world).collapse_into(loser, survivor) is True

        assert world.merged_into[loser] == survivor
        assert world.merged_into[survivor] is None
        assert loser in world.merged_into

    async def test_the_loser_sources_are_repointed(self, world: _World) -> None:
        survivor, loser = world.add(), world.add()
        world.source_owner = {"cover:a": loser, "cover:b": survivor}

        await _store(world).collapse_into(loser, survivor)

        assert world.source_owner == {"cover:a": survivor, "cover:b": survivor}

    async def test_a_chain_never_exceeds_one_hop(self, world: _World) -> None:
        # A -> B, y luego B se funde en C: A debe acabar en C, no en B.
        alias_a, loser_b, survivor_c = world.add(), world.add(), world.add()
        world.merged_into[alias_a] = loser_b

        await _store(world).collapse_into(loser_b, survivor_c)

        assert world.merged_into[alias_a] == survivor_c
        assert world.merged_into[loser_b] == survivor_c

    async def test_a_persistent_loser_makes_the_survivor_persistent(self, world: _World) -> None:
        survivor, loser = world.add(), world.add(persistence="persistent")

        await _store(world).collapse_into(loser, survivor)

        assert world.persistence[survivor] == "persistent"

    async def test_a_temporary_loser_leaves_the_survivor_as_it_was(self, world: _World) -> None:
        survivor, loser = world.add(), world.add()

        await _store(world).collapse_into(loser, survivor)

        assert world.persistence[survivor] == "temporary_ttl"
        assert _S._PROMOTE_SURVIVOR_SQL not in world.executed

    async def test_both_ids_and_the_repointed_aliases_are_notified_once(
        self, world: _World
    ) -> None:
        alias_a, loser_b, survivor_c = world.add(), world.add(), world.add()
        world.merged_into[alias_a] = loser_b

        await _store(world).collapse_into(loser_b, survivor_c)

        assert len(world.notified) == 1
        assert set(world.notified[0]) == {survivor_c, loser_b, alias_a}

    async def test_the_survivor_is_locked_before_anything_is_written(self, world: _World) -> None:
        survivor, loser = world.add(), world.add()

        await _store(world).collapse_into(loser, survivor)

        assert world.executed[0] is _S._LOCK_SURVIVOR_SQL
        assert "FOR UPDATE" in str(_S._LOCK_SURVIVOR_SQL)
        assert world.executed == [
            _S._LOCK_SURVIVOR_SQL,
            _S._MERGE_LOSER_SQL,
            _S._REPOINT_SOURCES_SQL,
            _S._COMPRESS_ALIASES_SQL,
        ]

    async def test_a_survivor_that_is_itself_an_alias_is_refused(self, world: _World) -> None:
        root = world.add()
        alias_survivor, loser = world.add(merged_into=root), world.add()

        assert await _store(world).collapse_into(loser, alias_survivor) is False

        assert world.merged_into[loser] is None
        assert world.notified == []
        assert world.executed == [_S._LOCK_SURVIVOR_SQL]

    async def test_a_missing_survivor_is_refused(self, world: _World) -> None:
        loser = world.add()

        assert await _store(world).collapse_into(loser, uuid.uuid4()) is False

        assert world.merged_into[loser] is None
        assert world.notified == []


class TestDevFetchDelay:
    ENV = config.ARTWORK_DEV_FETCH_DELAY_MS_ENV

    def test_it_is_honoured_in_development(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(self.ENV, "8000")

        assert config.load_artwork_dev_fetch_delay_seconds(is_development=True) == 8.0

    def test_it_is_ignored_in_production_with_a_warning(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(self.ENV, "8000")

        with caplog.at_level(logging.WARNING):
            delay = config.load_artwork_dev_fetch_delay_seconds(is_development=False)

        assert delay == 0.0
        assert self.ENV in caplog.text

    def test_empty_means_no_delay(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(self.ENV, "")

        assert config.load_artwork_dev_fetch_delay_seconds(is_development=True) == 0.0

    def test_it_is_capped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(self.ENV, "9999999")

        delay = config.load_artwork_dev_fetch_delay_seconds(is_development=True)

        assert delay == config.artwork_dev_fetch_delay_max_ms() / 1000
