"""El purgado de instancia deja rastro en el diario de seguridad, como `unlink` (una línea por vínculo borrado)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from melora.lastfm import instance_purge
from melora.lastfm.instance_purge import (
    _DELETE_LINK,
    _DELETE_PENDING,
    PurgeLockTimeout,
    PurgeWatermarkWriteError,
    purge_instance_lastfm_data,
)
from melora.platform.errors import PersonalizationLockTimeoutError
from melora.lastfm.purge_pending_marker import (
    LAST_PURGE_WATERMARK_NAME,
    PURGE_PENDING_MARKER_NAME,
    read_last_purge_watermark,
)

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
        self.gate_calls: list = []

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
def journal(monkeypatch, tmp_path):
    staged: list = []

    async def fake_record(connection, entry):
        connection.events.append("audit")

    async def fake_notify(connection, user_id, *args):
        connection.events.append("notify")

    async def fake_stage(connection, kind, payload, user_id=None, tombstone_id=None, *, now=None):
        connection.events.append("stage")
        staged.append((kind, dict(payload), user_id))
        return len(staged)

    async def fake_gate(connection, *, exclusive):
        # Sin tocar `events`: las pruebas comparan el orden de las sentencias; la posición se guarda aparte.
        connection.gate_calls.append((exclusive, len(connection.events)))

    monkeypatch.setattr(instance_purge, "acquire_personalization_instance_gate", fake_gate)
    monkeypatch.setattr(instance_purge, "record", fake_record)
    monkeypatch.setattr(instance_purge, "notify_status_changed", fake_notify)
    monkeypatch.setattr(instance_purge, "notify_mixes_invalidated", fake_notify)
    monkeypatch.setattr(instance_purge, "notify_link_changed", fake_notify)
    async def fake_flush(engine, path):
        engine._connection.events.append("flush")
        return len(staged)

    async def fake_unjournaled(engine, generations):
        return []  # el vaciado marca todo por omision; las pruebas que lo necesitan lo sustituyen

    monkeypatch.setattr(instance_purge, "stage", fake_stage)
    monkeypatch.setattr(instance_purge, "flush", fake_flush)
    monkeypatch.setattr(instance_purge, "_unjournaled_generations", fake_unjournaled)
    monkeypatch.setattr(instance_purge, "security_journal_directory", lambda: tmp_path)
    return staged


async def test_una_linea_por_usuario_con_vinculo_y_ninguna_por_quien_solo_tenia_pendiente(journal):
    connection = FakeConnection({_DELETE_LINK: [ALICE, BOB], _DELETE_PENDING: [CAROL]})

    await purge_instance_lastfm_data(FakeEngine(connection))

    assert len(journal) == 2
    assert {user_id for _, _, user_id in journal} == {ALICE, BOB}
    assert all(kind == "external_account_unlinked" for kind, _, _ in journal)
    assert all(payload == {"provider": "lastfm"} for _, payload, _ in journal)


async def test_la_purga_toma_la_puerta_exclusiva_antes_de_bloquear_los_vinculos(journal):
    connection = FakeConnection({})

    await purge_instance_lastfm_data(FakeEngine(connection))

    # Tras `set_config('lock_timeout')` (una sentencia) y antes de `LOCK TABLE lastfm_link`.
    assert connection.gate_calls == [(True, 1)]
    assert connection.events[1] is instance_purge._LOCK_LINKS


async def test_si_la_puerta_vence_la_purga_falla_como_timeout_y_no_borra_nada(journal, monkeypatch):
    connection = FakeConnection({})

    async def expired_gate(connection, *, exclusive):
        raise PersonalizationLockTimeoutError("vencida")

    monkeypatch.setattr(instance_purge, "acquire_personalization_instance_gate", expired_gate)

    with pytest.raises(PurgeLockTimeout):
        await purge_instance_lastfm_data(FakeEngine(connection))

    assert instance_purge._LOCK_LINKS not in connection.events


async def test_sin_vinculos_no_registra_nada(journal):
    connection = FakeConnection({_DELETE_PENDING: [CAROL]})

    await purge_instance_lastfm_data(FakeEngine(connection))

    assert journal == []
    assert "stage" not in connection.events


async def test_con_cero_vinculos_se_vacia_el_diario_igualmente(journal):
    # Filas espejo de una ejecucion anterior (volumen `:ro`) siguen sin volcar y solo esta llamada las drena.
    connection = FakeConnection({})

    await purge_instance_lastfm_data(FakeEngine(connection))

    assert connection.events.count("flush") == 1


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

    async def still_pending(engine, generations):
        return list(generations)

    monkeypatch.setattr(instance_purge, "flush", failing_flush)
    monkeypatch.setattr(instance_purge, "_unjournaled_generations", still_pending)
    connection = FakeConnection({_DELETE_LINK: [ALICE]})
    caplog.set_level("INFO")

    counts = await purge_instance_lastfm_data(FakeEngine(connection))

    assert counts.links == 1
    assert counts.journal_flushed is False
    assert "lastfm.instance_purge.journal_flush_failed error=OSError" in caplog.text
    assert "lastfm.instance_purge.journal_flush_incomplete pending=1 staged=1" in caplog.text
    assert "journal_flushed=0" in caplog.text
    assert "secreta" not in caplog.text


async def test_si_el_vaciado_falla_pero_la_identidad_dice_que_todo_esta_volcado_cuenta_como_completo(
    journal, monkeypatch, caplog
):
    # `api` anexa justo nuestras lineas y tiene el cerrojo: `flush` vence, pero nada queda pendiente.
    async def failing_flush(engine, path):
        raise OSError("cerrojo")

    monkeypatch.setattr(instance_purge, "flush", failing_flush)
    caplog.set_level("INFO")

    counts = await purge_instance_lastfm_data(FakeEngine(FakeConnection({_DELETE_LINK: [ALICE]})))

    assert counts.journal_flushed is True
    assert "lastfm.instance_purge.journal_flush_failed error=OSError" in caplog.text
    assert "journal_flushed=1" in caplog.text


async def test_con_generaciones_vacias_un_vaciado_que_falla_no_cuenta_como_completo(journal, monkeypatch, caplog):
    # Sin generaciones propias no hay identidad que comprobar: la verdad la tiene `flush`. Reejecucion que drena filas
    # de una ejecucion anterior y falla (cerrojo, disco): no puede informar exito (el comando sale con 1). El aviso del marcador se borra igual: depende del commit, no del vaciado.
    async def failing_flush(engine, path):
        raise OSError("cerrojo")

    monkeypatch.setattr(instance_purge, "flush", failing_flush)
    caplog.set_level("INFO")

    counts = await purge_instance_lastfm_data(FakeEngine(FakeConnection({})))

    assert counts.journal_flushed is False
    assert "lastfm.instance_purge.journal_flush_failed error=OSError" in caplog.text
    assert "journal_flushed=0" in caplog.text


@pytest.fixture
def real_seam(monkeypatch):
    """Deshace el doble de `_unjournaled_generations` y dobla las dos consultas del paquete del diario."""
    asked: dict = {"own": [], "any": 0}
    state: dict = {"foreign_pending": []}

    async def fake_own(engine, generations):
        asked["own"].append(list(generations))
        return []  # las propias estan volcadas; lo ajeno no les afecta

    async def fake_any(engine):
        asked["any"] += 1
        return list(state["foreign_pending"])

    monkeypatch.setattr(instance_purge, "_unjournaled_generations", _REAL_UNJOURNALED)
    monkeypatch.setattr(instance_purge, "unjournaled_generations", fake_own)
    monkeypatch.setattr(instance_purge, "any_unjournaled_generation", fake_any)
    return asked, state


_REAL_UNJOURNALED = instance_purge._unjournaled_generations


async def test_con_generaciones_vacias_una_fila_ajena_sin_volcar_no_cuenta_como_completo(journal, real_seam):
    # `flush` se queda corto sin lanzar (hueco de generacion): con la lista vacia hay que preguntar por CUALQUIERA.
    asked, state = real_seam
    state["foreign_pending"] = [7]

    counts = await purge_instance_lastfm_data(FakeEngine(FakeConnection({})))

    assert counts.journal_flushed is False
    assert asked["any"] == 1


async def test_con_generaciones_vacias_y_todo_volcado_cuenta_como_completo(journal, real_seam):
    asked, _ = real_seam

    counts = await purge_instance_lastfm_data(FakeEngine(FakeConnection({})))

    assert counts.journal_flushed is True
    assert asked["any"] == 1


async def test_con_generaciones_propias_solo_se_pregunta_por_las_propias_aunque_haya_filas_ajenas(journal, real_seam):
    # La asimetria deliberada: con `api` vivo siempre puede haber pendientes de otro, y eso no es un fallo del purgado.
    asked, state = real_seam
    state["foreign_pending"] = [99]

    counts = await purge_instance_lastfm_data(FakeEngine(FakeConnection({_DELETE_LINK: [ALICE]})))

    assert counts.journal_flushed is True
    assert asked["any"] == 0
    assert asked["own"] == [[1]]


async def test_si_una_generacion_propia_sigue_sin_marcar_el_vaciado_no_cuenta_como_completo(journal, monkeypatch):
    async def still_pending(engine, generations):
        return [generations[-1]]

    monkeypatch.setattr(instance_purge, "_unjournaled_generations", still_pending)

    counts = await purge_instance_lastfm_data(FakeEngine(FakeConnection({_DELETE_LINK: [ALICE, BOB]})))

    assert counts.journal_flushed is False


async def test_si_otro_vaciador_ya_anexo_mis_lineas_el_vaciado_cuenta_como_completo(journal, monkeypatch):
    # `flush` devuelve 0 (las filas ya estaban anexadas y marcadas por `api`): con un recuento era una falsa alarma.
    async def flush_that_appends_nothing(engine, path):
        return 0

    checked: list = []

    async def all_marked(engine, generations):
        checked.append(list(generations))
        return []

    monkeypatch.setattr(instance_purge, "flush", flush_that_appends_nothing)
    monkeypatch.setattr(instance_purge, "_unjournaled_generations", all_marked)

    counts = await purge_instance_lastfm_data(FakeEngine(FakeConnection({_DELETE_LINK: [ALICE, BOB]})))

    assert counts.journal_flushed is True
    assert checked == [[1, 2]]


async def test_la_marca_de_agua_se_escribe_antes_del_vaciado_y_antes_de_borrar_el_marcador(
    journal, monkeypatch, tmp_path
):
    marker = tmp_path / PURGE_PENDING_MARKER_NAME
    marker.write_text("pendiente", encoding="utf-8")
    connection = FakeConnection({_DELETE_LINK: [ALICE]})
    seen_at_flush: list = []

    def fake_watermark(directory, purged_at=None):
        connection.events.append("watermark")
        seen_at_flush.append(purged_at)

    async def recording_flush(engine, path):
        connection.events.append("flush")
        assert marker.exists()
        return 1

    monkeypatch.setattr(instance_purge, "write_last_purge_watermark", fake_watermark)
    monkeypatch.setattr(instance_purge, "flush", recording_flush)

    await purge_instance_lastfm_data(FakeEngine(connection))

    assert connection.events.index("commit") < connection.events.index("watermark") < connection.events.index("flush")
    assert seen_at_flush[0] is not None and seen_at_flush[0].tzinfo is not None


async def test_si_la_marca_falla_se_vacia_se_registra_el_purgado_y_el_marcador_se_conserva(
    journal, monkeypatch, tmp_path, caplog
):
    marker = tmp_path / PURGE_PENDING_MARKER_NAME
    marker.write_text("pendiente", encoding="utf-8")
    connection = FakeConnection({_DELETE_LINK: [ALICE]})

    def failing_watermark(directory, purged_at=None):
        raise PermissionError("read-only")

    monkeypatch.setattr(instance_purge, "write_last_purge_watermark", failing_watermark)
    caplog.set_level("INFO")

    with pytest.raises(PurgeWatermarkWriteError):
        await purge_instance_lastfm_data(FakeEngine(connection))

    assert "flush" in connection.events
    assert "lastfm.instance_purged" in caplog.text
    assert marker.exists()


async def test_el_fallo_de_la_marca_se_registra_al_capturarlo_antes_del_vaciado(journal, monkeypatch, caplog):
    connection = FakeConnection({_DELETE_LINK: [ALICE]})
    logged_before_flush: list[bool] = []

    def failing_watermark(directory, purged_at=None):
        raise PermissionError("C:/ruta/secreta")

    async def flush_checks_log(engine, path):
        logged_before_flush.append("lastfm.instance_purge.watermark_write_failed error=PermissionError" in caplog.text)
        return 0

    monkeypatch.setattr(instance_purge, "write_last_purge_watermark", failing_watermark)
    monkeypatch.setattr(instance_purge, "flush", flush_checks_log)

    with pytest.raises(PurgeWatermarkWriteError):
        await purge_instance_lastfm_data(FakeEngine(connection))

    assert logged_before_flush == [True]
    assert "secreta" not in caplog.text


async def test_un_vaciado_completo_o_sin_lineas_que_anexar_cuenta_como_completo(journal):
    with_lines = await purge_instance_lastfm_data(FakeEngine(FakeConnection({_DELETE_LINK: [ALICE]})))
    without_lines = await purge_instance_lastfm_data(FakeEngine(FakeConnection({})))

    assert with_lines.journal_flushed is True
    assert without_lines.journal_flushed is True


async def test_la_marca_de_agua_se_escribe_despues_de_confirmar(journal, monkeypatch):
    connection = FakeConnection({_DELETE_LINK: [ALICE]})

    def fake_watermark(directory, purged_at=None):
        connection.events.append("watermark")

    monkeypatch.setattr(instance_purge, "write_last_purge_watermark", fake_watermark)

    await purge_instance_lastfm_data(FakeEngine(connection))

    assert connection.events.index("commit") < connection.events.index("watermark")


async def test_la_marca_de_agua_se_escribe_con_cero_usuarios_vinculados(journal, tmp_path):
    assert read_last_purge_watermark(tmp_path) is None

    await purge_instance_lastfm_data(FakeEngine(FakeConnection({})))

    assert (tmp_path / LAST_PURGE_WATERMARK_NAME).exists()
    assert read_last_purge_watermark(tmp_path) is not None


async def test_si_la_transaccion_falla_no_se_escribe_la_marca_de_agua(monkeypatch, journal, tmp_path):
    async def failing_stage(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(instance_purge, "stage", failing_stage)

    with pytest.raises(RuntimeError):
        await purge_instance_lastfm_data(FakeEngine(FakeConnection({_DELETE_LINK: [ALICE]})))

    assert not (tmp_path / LAST_PURGE_WATERMARK_NAME).exists()


async def test_si_la_marca_de_agua_no_se_escribe_el_fallo_sale_con_los_recuentos(journal, monkeypatch):
    def failing_watermark(directory, purged_at=None):
        raise PermissionError("read-only")

    monkeypatch.setattr(instance_purge, "write_last_purge_watermark", failing_watermark)

    with pytest.raises(PurgeWatermarkWriteError) as raised:
        await purge_instance_lastfm_data(FakeEngine(FakeConnection({_DELETE_LINK: [ALICE]})))

    assert raised.value.counts.links == 1
    assert isinstance(raised.value.__cause__, PermissionError)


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
