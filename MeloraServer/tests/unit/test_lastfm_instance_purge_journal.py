"""El purgado de instancia deja rastro en el diario de seguridad, como `unlink` (una línea por vínculo borrado)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from melora.lastfm import instance_purge
from melora.lastfm.instance_purge import _DELETE_LINK, _DELETE_PENDING, purge_instance_lastfm_data
from melora.lastfm.purge_pending_marker import PURGE_PENDING_MARKER_NAME

ALICE = uuid.uuid4()
BOB = uuid.uuid4()
CAROL = uuid.uuid4()  # sólo con pendiente, sin vínculo


class FakeResult:
    def __init__(self, user_ids):
        self._rows = [SimpleNamespace(user_id=user_id) for user_id in user_ids]
        self.rowcount = len(self._rows)

    def all(self):
        return self._rows


class FakeConnection:
    def __init__(self, rows_by_statement):
        self._rows_by_statement = rows_by_statement
        self.events: list = []

    async def execute(self, statement, parameters=None):
        self.events.append(statement)
        return FakeResult(self._rows_by_statement.get(statement, []))


class FakeEngine:
    def __init__(self, connection):
        self._connection = connection

    @asynccontextmanager
    async def begin(self):
        yield self._connection
        self._connection.events.append("commit")


@pytest.fixture
def journal(monkeypatch):
    staged: list = []

    async def fake_record(connection, entry):
        connection.events.append("audit")

    async def fake_notify(connection, user_id, *args):
        connection.events.append("notify")

    async def fake_stage(connection, kind, payload, user_id=None, tombstone_id=None, *, now=None):
        connection.events.append("stage")
        staged.append((kind, dict(payload), user_id))
        return len(staged)

    monkeypatch.setattr(instance_purge, "record", fake_record)
    monkeypatch.setattr(instance_purge, "notify_status_changed", fake_notify)
    monkeypatch.setattr(instance_purge, "notify_mixes_invalidated", fake_notify)
    monkeypatch.setattr(instance_purge, "notify_link_changed", fake_notify)
    async def fake_flush(engine, path):
        engine._connection.events.append("flush")
        return 0

    monkeypatch.setattr(instance_purge, "stage", fake_stage)
    monkeypatch.setattr(instance_purge, "flush", fake_flush)
    monkeypatch.setattr(instance_purge, "security_journal_directory", lambda: Path("journal-dir"))
    return staged


async def test_una_linea_por_usuario_con_vinculo_y_ninguna_por_quien_solo_tenia_pendiente(journal):
    connection = FakeConnection({_DELETE_LINK: [ALICE, BOB], _DELETE_PENDING: [CAROL]})

    await purge_instance_lastfm_data(FakeEngine(connection))

    assert len(journal) == 2
    assert {user_id for _, _, user_id in journal} == {ALICE, BOB}
    assert all(kind == "external_account_unlinked" for kind, _, _ in journal)
    assert all(payload == {"provider": "lastfm"} for _, payload, _ in journal)


async def test_sin_vinculos_no_registra_nada(journal):
    connection = FakeConnection({_DELETE_PENDING: [CAROL]})

    await purge_instance_lastfm_data(FakeEngine(connection))

    assert journal == []
    assert "stage" not in connection.events


async def test_las_lineas_van_despues_de_borrar_y_al_final_de_todo(journal):
    connection = FakeConnection({_DELETE_LINK: [ALICE, BOB]})

    await purge_instance_lastfm_data(FakeEngine(connection))

    events = connection.events
    assert events.index(_DELETE_LINK) < events.index("stage")
    first_stage = events.index("stage")
    assert set(events[first_stage : events.index("commit")]) == {"stage"}


async def test_vacia_el_diario_una_vez_confirmado_el_purgado(journal):
    connection = FakeConnection({_DELETE_LINK: [ALICE]})

    await purge_instance_lastfm_data(FakeEngine(connection))

    events = connection.events
    assert events.count("flush") == 1
    assert events.index("stage") < events.index("commit") < events.index("flush")


async def test_el_purgado_borra_el_marcador_de_purgado_pendiente_y_solo_despues_de_confirmar(
    journal, monkeypatch, tmp_path
):
    monkeypatch.setattr(instance_purge, "security_journal_directory", lambda: tmp_path)
    marker = tmp_path / PURGE_PENDING_MARKER_NAME
    marker.write_text("pendiente", encoding="utf-8")
    connection = FakeConnection({_DELETE_LINK: [ALICE]})

    async def flush_sees_marker(engine, path):
        assert marker.exists()  # el aviso sigue hasta que el purgado esta confirmado y volcado
        return 0

    monkeypatch.setattr(instance_purge, "flush", flush_sees_marker)

    await purge_instance_lastfm_data(FakeEngine(connection))

    assert not marker.exists()


async def test_si_la_transaccion_falla_el_marcador_se_conserva(monkeypatch, journal, tmp_path):
    monkeypatch.setattr(instance_purge, "security_journal_directory", lambda: tmp_path)
    marker = tmp_path / PURGE_PENDING_MARKER_NAME
    marker.write_text("pendiente", encoding="utf-8")

    async def failing_stage(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(instance_purge, "stage", failing_stage)

    with pytest.raises(RuntimeError):
        await purge_instance_lastfm_data(FakeEngine(FakeConnection({_DELETE_LINK: [ALICE]})))

    assert marker.exists()


async def test_si_el_vaciado_falla_el_purgado_no_se_aborta_y_se_registra_sin_mensaje(journal, monkeypatch, caplog):
    async def failing_flush(engine, path):
        raise OSError("C:/ruta/secreta/journal.jsonl")

    monkeypatch.setattr(instance_purge, "flush", failing_flush)
    connection = FakeConnection({_DELETE_LINK: [ALICE]})

    counts = await purge_instance_lastfm_data(FakeEngine(connection))

    assert counts.links == 1
    assert "lastfm.instance_purge.journal_flush_failed error=OSError" in caplog.text
    assert "secreta" not in caplog.text


async def test_si_la_transaccion_falla_no_se_vacia(monkeypatch, journal):
    async def failing_stage(*args, **kwargs):
        raise RuntimeError("diario caido")

    monkeypatch.setattr(instance_purge, "stage", failing_stage)
    connection = FakeConnection({_DELETE_LINK: [ALICE]})

    with pytest.raises(RuntimeError):
        await purge_instance_lastfm_data(FakeEngine(connection))

    assert "flush" not in connection.events


async def test_si_el_diario_falla_la_excepcion_sale_de_la_transaccion(monkeypatch, journal):
    async def failing_stage(*args, **kwargs):
        raise RuntimeError("diario caido")

    monkeypatch.setattr(instance_purge, "stage", failing_stage)
    connection = FakeConnection({_DELETE_LINK: [ALICE]})

    # Sin captura: `engine.begin()` revierte el borrado al propagarse. El rollback real contra PostgreSQL queda
    # para una prueba de integración; aquí sólo se fija que nada traga el fallo.
    with pytest.raises(RuntimeError, match="diario caido"):
        await purge_instance_lastfm_data(FakeEngine(connection))
