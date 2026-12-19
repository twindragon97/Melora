"""Purga de instancia de Last.fm y loved: sentencias, recuentos, resumen de auditoría y explicación."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from melora.lastfm import instance_purge
from melora.lastfm.instance_purge import (
    _DELETE_LOVED_ITEMS,
    _DELETE_LOVED_SYNC,
    _DELETE_LOVE_SENT,
    _EXPIRE_LOVED_CASES,
    PURGE_EXPLANATION,
    purge_instance_lastfm_data,
)

ALICE = uuid.uuid4()
BOB = uuid.uuid4()
CAROL = uuid.uuid4()


class FakeResult:
    def __init__(self, user_ids):
        self._rows = [SimpleNamespace(user_id=user_id) for user_id in user_ids]
        self.rowcount = len(self._rows)

    def all(self):
        return self._rows


class FakeConnection:
    def __init__(self, rows_by_statement):
        self._rows_by_statement = rows_by_statement
        self.executed: list = []

    async def execute(self, statement, parameters=None):
        self.executed.append(statement)
        return FakeResult(self._rows_by_statement.get(statement, []))


class FakeEngine:
    def __init__(self, connection):
        self._connection = connection

    @asynccontextmanager
    async def begin(self):
        yield self._connection


@pytest.fixture
def audited(monkeypatch, tmp_path):
    entries: list = []
    notified: list = []

    async def fake_flush(engine, path):
        return 0

    monkeypatch.setattr(instance_purge, "flush", fake_flush)

    async def fake_gate(connection, *, exclusive):
        return None

    monkeypatch.setattr(instance_purge, "acquire_personalization_instance_gate", fake_gate)

    async def fake_record(connection, entry):
        entries.append(entry)

    async def fake_notify(connection, user_id, *args):
        notified.append(user_id)

    monkeypatch.setattr(instance_purge, "record", fake_record)
    monkeypatch.setattr(instance_purge, "notify_status_changed", fake_notify)
    monkeypatch.setattr(instance_purge, "notify_mixes_invalidated", fake_notify)
    monkeypatch.setattr(instance_purge, "notify_link_changed", fake_notify)
    return SimpleNamespace(entries=entries, notified=notified, directory=tmp_path)


def _facts(entry) -> dict:
    return {key.value: value for key, value in entry.change_summary.facts}


async def test_purga_borra_loved_y_caduca_expedientes_en_ese_orden(audited):
    connection = FakeConnection({})

    await purge_instance_lastfm_data(FakeEngine(connection), instance_directory=audited.directory)

    order = connection.executed
    assert order.index(_DELETE_LOVE_SENT) < order.index(_DELETE_LOVED_ITEMS)
    # Ítems antes que expedientes: un `open_case` en vuelo no deja un expediente abierto sin ítem.
    assert order.index(_DELETE_LOVED_ITEMS) < order.index(_DELETE_LOVED_SYNC) < order.index(_EXPIRE_LOVED_CASES)


async def test_recuentos_en_resultado_resumen_y_usuarios_afectados(audited):
    connection = FakeConnection(
        {
            _DELETE_LOVED_ITEMS: [ALICE, ALICE, BOB],
            _DELETE_LOVED_SYNC: [ALICE, BOB],
            _EXPIRE_LOVED_CASES: [CAROL],
        }
    )

    counts = await purge_instance_lastfm_data(FakeEngine(connection), instance_directory=audited.directory)

    assert (counts.loved_items, counts.loved_syncs, counts.loved_cases) == (3, 2, 1)
    assert counts.affected_users == 3
    facts = _facts(audited.entries[0])
    assert (facts["loved_item_count"], facts["loved_sync_count"], facts["loved_case_count"]) == (3, 2, 1)
    assert set(audited.notified) == {ALICE, BOB, CAROL}


def test_expediente_solo_si_abierto_sin_pista_y_de_loved():
    sql = " ".join(str(_EXPIRE_LOVED_CASES).split())

    assert "SET state = 'expired', failure_kind = NULL, updated_at = now()" in sql
    assert "request_kind = 'loved_sync'" in sql
    assert "track_id IS NULL" in sql
    assert "state IN ('queued', 'needs_choice', 'transient_failure')" in sql
    assert "requested_by_user_id AS user_id" in sql


def test_borrados_de_loved_son_globales():
    assert str(_DELETE_LOVED_ITEMS) == "DELETE FROM lastfm_loved_item RETURNING user_id"
    assert str(_DELETE_LOVED_SYNC) == "DELETE FROM lastfm_loved_sync RETURNING user_id"


def test_la_explicacion_dice_que_los_likes_no_se_tocan():
    assert "lo importado de los loved de Last.fm de cada usuario (no los likes)" in PURGE_EXPLANATION
    assert "expedientes de emparejamiento abiertos" in PURGE_EXPLANATION
