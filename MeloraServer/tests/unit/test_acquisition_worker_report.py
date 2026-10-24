"""S3c: el worker informa de cada cierre con `melora_scheduler_report`.

Se vigila lo que decide el worker, no el SQL de la función: la señal que sale
de cada clase de fallo, que el informe sea la primera sentencia del cierre,
que `MLR02` no cierre nada y que el evento de salud se valide antes de
escribirse (ADR-0028 §2.4, §4.1; spec m15 §1.3, D2-S.2).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

from melora.acquisition import worker
from melora.acquisition.models import FailureClass, SchedulerOutcome
from melora.acquisition.worker import AcquisitionWorker
from melora.providers.audio_source import AudioSourceError
from tests.unit.test_acquisition_worker import (
    _WORKER_SETTINGS,
    _claimed,
    _FakeAudioSource,
    _no_jitter,
    _patch_claim_and_input,
    _RecordingEngine,
)

pytestmark = pytest.mark.asyncio

def _worker_for(engine: _RecordingEngine, error: Exception, tmp_path: Path) -> AcquisitionWorker:
    return AcquisitionWorker(
        engine=engine,
        audio_source=_FakeAudioSource(error=error),
        settings=_WORKER_SETTINGS,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )


def _report_params(engine: _RecordingEngine) -> dict[str, Any]:
    return next(
        params for sql, params in engine.connection.calls if "melora_scheduler_report" in sql
    )


@pytest.mark.parametrize("outcome", list(SchedulerOutcome))
async def test_el_worker_informa_la_senal_que_trae_el_error(
    outcome: SchedulerOutcome, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """La señal sale del proveedor, no de la clase: `FORBIDDEN` es `bot_check` o
    `neutral` según el texto (ADR-0028 §4.1). Mutación: derivarla de la clase."""
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    engine = _RecordingEngine()
    error = AudioSourceError("x", failure_class=FailureClass.FORBIDDEN, scheduler_outcome=outcome)
    w = _worker_for(engine, error, tmp_path)

    await w.run_once()

    params = _report_params(engine)
    assert params["outcome"] == outcome.value
    assert params["job_id"] == claimed.id
    assert params["attempt_no"] == claimed.attempt_no
    assert params["worker_id"] == w.worker_id


@pytest.mark.parametrize("failure_class", [FailureClass.RATE_LIMITED, FailureClass.NOT_FOUND])
async def test_un_error_sin_senal_es_neutral_aunque_su_clase_sea_de_bloqueo(
    failure_class: FailureClass, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_claim_and_input(monkeypatch, _claimed())
    engine = _RecordingEngine()
    w = _worker_for(engine, AudioSourceError("x", failure_class=failure_class), tmp_path)

    await w.run_once()

    assert _report_params(engine)["outcome"] == "neutral"


async def test_el_plazo_global_informa_neutral(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_claim_and_input(monkeypatch, _claimed())
    engine = _RecordingEngine()
    w = _worker_for(engine, TimeoutError(), tmp_path)

    await w.run_once()

    assert _report_params(engine)["outcome"] == "neutral"


async def test_el_informe_es_la_primera_sentencia_del_cierre(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mutación: mover la llamada al informe tras `_MARK_FAILED_BY_WORKER_SQL`."""
    _patch_claim_and_input(monkeypatch, _claimed(attempts=0))
    engine = _RecordingEngine()
    w = _worker_for(engine, AudioSourceError("x", failure_class=FailureClass.NOT_FOUND), tmp_path)

    await w.run_once()

    statements = [sql for sql, _ in engine.connection.calls if "SET source_ref" not in sql]
    assert "melora_scheduler_report" in statements[0]
    assert sum("melora_scheduler_report" in sql for sql in statements) == 1
    assert any("state = 'failed'" in sql for sql in statements[1:])


async def test_mlr02_no_cierra_nada_ni_registra_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Mutación: cambiar `_ATTEMPT_LOST_SQLSTATE` por otro código."""
    _patch_claim_and_input(monkeypatch, _claimed(attempts=0))
    orig = type("Orig", (Exception,), {"sqlstate": "MLR02"})("intento perdido")
    engine = _RecordingEngine(report_error=DBAPIError("SELECT 1", {}, orig))
    w = _worker_for(engine, AudioSourceError("x", failure_class=FailureClass.TRANSIENT), tmp_path)

    with caplog.at_level(logging.DEBUG, logger="melora.acquisition.worker"):
        await w.run_once()

    statements = [sql for sql, _ in engine.connection.calls if "SET source_ref" not in sql]
    assert len(statements) == 1 and "melora_scheduler_report" in statements[0]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_otro_error_del_informe_se_propaga(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_claim_and_input(monkeypatch, _claimed(attempts=0))
    orig = type("Orig", (Exception,), {"sqlstate": "XX000"})("otro")
    engine = _RecordingEngine(report_error=DBAPIError("SELECT 1", {}, orig))
    w = _worker_for(engine, AudioSourceError("x", failure_class=FailureClass.TRANSIENT), tmp_path)

    with pytest.raises(DBAPIError):
        await w.run_once()


@pytest.mark.parametrize("event", worker._SCHEDULER_HEALTH_EVENTS)
async def test_el_evento_valido_se_registra(
    event: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    claimed = _claimed(attempts=0)
    _patch_claim_and_input(monkeypatch, claimed)
    engine = _RecordingEngine(report_event=event)
    w = _worker_for(engine, AudioSourceError("x", failure_class=FailureClass.RATE_LIMITED), tmp_path)

    with caplog.at_level(logging.WARNING, logger="melora.acquisition.worker"):
        await w.run_once()

    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("scheduler_health")]
    assert lines == [f"scheduler_health event={event}"]
    assert str(claimed.id) not in lines[0]


async def test_el_evento_desconocido_no_filtra_su_texto(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Mutación: quitar la comprobación contra `_SCHEDULER_HEALTH_EVENTS`."""
    _patch_claim_and_input(monkeypatch, _claimed(attempts=0))
    secret = "usuario-3f2a-lista-de-la-racha"
    engine = _RecordingEngine(report_event=secret)
    w = _worker_for(engine, AudioSourceError("x", failure_class=FailureClass.RATE_LIMITED), tmp_path)

    with caplog.at_level(logging.DEBUG, logger="melora.acquisition.worker"):
        await w.run_once()

    assert "scheduler_health_unknown" in caplog.text
    assert secret not in caplog.text


async def test_sin_evento_no_se_registra_linea_de_salud(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _patch_claim_and_input(monkeypatch, _claimed(attempts=0))
    engine = _RecordingEngine(report_event=None)
    w = _worker_for(engine, AudioSourceError("x", failure_class=FailureClass.RATE_LIMITED), tmp_path)

    with caplog.at_level(logging.DEBUG, logger="melora.acquisition.worker"):
        await w.run_once()

    assert "scheduler_health" not in caplog.text


def test_set_phase_exige_el_intento_abierto() -> None:
    sql = str(worker._SET_PHASE_SQL)
    assert "attempt_no = :attempt_no AND ended_at IS NULL" in sql
