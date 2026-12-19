"""La guarda del turno de generación: claves de personalización y época de purga, con una conexión falsa."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace

import pytest

from melora.personalization import generation_state_store, mix_publisher_store
from melora.personalization.batch_plan import DISCOVERY
from melora.personalization.generation_state_store import TurnGuard, hold_turn_guard
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from melora.platform.errors import PersonalizationLockTimeoutError

USER = uuid.uuid4()


class _Connection:
    def __init__(self, *, epoch_matches: bool) -> None:
        self.epoch_matches = epoch_matches
        self.statements: list[str] = []

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        self.statements.append(sql)
        if "purge_epoch" in sql:
            return SimpleNamespace(first=lambda: (1,) if self.epoch_matches else None)
        row = SimpleNamespace(id=uuid.uuid4(), current_generation=1)
        return SimpleNamespace(first=lambda: row, scalar_one=lambda: 0, rowcount=1)


class _Engine:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    @asynccontextmanager
    async def begin(self):
        yield self._connection


def _record_locks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    taken: list[str] = []

    async def gate(_connection, *, exclusive: bool) -> None:
        taken.append("gate-exclusive" if exclusive else "gate-shared")

    async def user_lock(_connection, user_id) -> None:
        taken.append(f"user:{user_id}")

    monkeypatch.setattr(generation_state_store, "acquire_personalization_instance_gate", gate)
    monkeypatch.setattr(generation_state_store, "acquire_personalization_user_lock", user_lock)
    return taken


@pytest.mark.asyncio
@pytest.mark.parametrize("epoch_matches", [True, False])
async def test_la_guarda_toma_la_puerta_compartida_y_la_del_usuario_antes_de_comparar(
    monkeypatch: pytest.MonkeyPatch, epoch_matches: bool
) -> None:
    taken = _record_locks(monkeypatch)
    connection = _Connection(epoch_matches=epoch_matches)

    assert await hold_turn_guard(connection, TurnGuard(USER, 2)) is epoch_matches  # type: ignore[arg-type]

    assert taken == ["gate-shared", f"user:{USER}"]
    assert len(connection.statements) == 1 and "purge_epoch" in connection.statements[0]


@pytest.mark.asyncio
async def test_una_regeneracion_con_la_epoca_cambiada_no_escribe_nada(monkeypatch: pytest.MonkeyPatch) -> None:
    _record_locks(monkeypatch)
    connection = _Connection(epoch_matches=False)
    announced: list[str] = []

    async def announce(_connection, _guard) -> None:
        announced.append("announce")

    monkeypatch.setattr(PostgresMixPublisherStore, "_announce", staticmethod(announce))
    store = PostgresMixPublisherStore(_Engine(connection))  # type: ignore[arg-type]
    tracks = [uuid.uuid4() for _ in range(25)]

    result = await store.publish_regeneration(TurnGuard(USER, 1), (DISCOVERY, 0), tracks, jitter_fraction=0.0)

    assert result.published is False
    assert not [sql for sql in connection.statements if sql.startswith(("INSERT", "UPDATE", "DELETE"))]
    assert announced == []


@pytest.mark.asyncio
async def test_un_cerrojo_vencido_es_no_publicado(monkeypatch: pytest.MonkeyPatch) -> None:
    async def gate(_connection, *, exclusive: bool) -> None:
        raise PersonalizationLockTimeoutError("vencido")

    monkeypatch.setattr(generation_state_store, "acquire_personalization_instance_gate", gate)
    store = PostgresMixPublisherStore(_Engine(_Connection(epoch_matches=True)))  # type: ignore[arg-type]

    result = await store.publish_regeneration(TurnGuard(USER, 0), (DISCOVERY, 0), [uuid.uuid4()] * 25, jitter_fraction=0.0)

    assert result.published is False and result.link_lost is True
    assert await store.defer_overdue_regenerations(TurnGuard(USER, 0), timedelta(hours=1)) == 0


@pytest.mark.asyncio
async def test_record_turn_con_cerrojo_vencido_no_tumba_el_turno(monkeypatch: pytest.MonkeyPatch) -> None:
    async def gate(_connection, *, exclusive: bool) -> None:
        raise PersonalizationLockTimeoutError("vencido")

    monkeypatch.setattr(generation_state_store, "acquire_personalization_instance_gate", gate)
    store = generation_state_store.PostgresGenerationStateStore(_Engine(_Connection(epoch_matches=True)))  # type: ignore[arg-type]

    await store.record_turn(
        TurnGuard(USER, 0), "ok", counts_toward_cycle=True, next_not_before=None, demand_after="none", needs_tag_fill=False
    )


def test_el_publicador_no_importa_la_guarda_de_lastfm() -> None:
    assert not hasattr(mix_publisher_store, "LinkGuard")
