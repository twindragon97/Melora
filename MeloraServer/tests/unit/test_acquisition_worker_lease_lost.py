"""M15 F13: lo que pasa al final de un intento cuando la lease se pierde.

1. El latido que devuelve `False` durante el cierre no cancela el intento.
2. Las dos ramas de lease perdida (cancelado, `MLR02`) borran su temporal.
3. Perdida la lease al publicar, el intento sigue y el asset se publica.
4. El aviso de salud sale una vez por intento aunque el cierre se repita.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from melora.acquisition import worker
from melora.acquisition.models import FailureClass
from melora.acquisition.worker import AcquisitionWorker, WorkerSettings
from melora.providers.audio_source import AcquiredAudio, AudioSourceError
from tests.unit.test_acquisition_worker import (
    _BACKOFF,
    _claimed,
    _FakeAudioSource,
    _patch_claim_and_input,
    _RecordingEngine,
)
from tests.unit.test_acquisition_worker_close_retry import (
    _db_error,
    _engine_with,
    _ScriptedConnection,
)

pytestmark = pytest.mark.asyncio

_FAST_HEARTBEAT = WorkerSettings(heartbeat_interval_seconds=0.01, backoff=_BACKOFF)
_LEASE_LOST_LOG = "lease perdida"


def _renew_false_and_signal() -> tuple[AsyncMock, asyncio.Event]:
    renewed = asyncio.Event()

    async def renew(*args: Any, **kwargs: Any) -> bool:
        renewed.set()
        return False

    return AsyncMock(side_effect=renew), renewed


class _WaitingConnection(_ScriptedConnection):
    """El informe espera a que el latido haya devuelto `False` y deja pasar un
    rato para que el callback del latido actúe antes de que el cierre acabe.
    """

    def __init__(self, renewed: asyncio.Event) -> None:
        super().__init__([])
        self._renewed = renewed

    async def scalar(self, stmt: Any, params: dict[str, Any] | None = None) -> Any:
        if stmt is worker._SCHEDULER_REPORT_SQL:
            await self._renewed.wait()
            await asyncio.sleep(0.05)
        return await super().scalar(stmt, params)


class _FailsAfterReportConnection(_ScriptedConnection):
    """El informe devuelve un evento y la primera escritura posterior aborta la
    transacción (`40P01`): el cuerpo reintentado ya ha visto el evento.
    """

    def __init__(self) -> None:
        super().__init__([])
        self._report_event = "bot_check"
        self._has_failed = False

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> Any:
        if stmt is worker._FINISH_JOB_ATTEMPT_SQL and not self._has_failed:
            self._has_failed = True
            raise _db_error("40P01")
        return await super().execute(stmt, params)


def _make_worker(
    engine: _RecordingEngine, source: _FakeAudioSource, tmp_path: Path, **kwargs: Any
) -> AcquisitionWorker:
    return AcquisitionWorker(
        engine=engine, audio_source=source, settings=_FAST_HEARTBEAT, tmp_jobs_root=tmp_path, **kwargs
    )


async def test_el_latido_que_devuelve_false_durante_el_cierre_no_cancela_el_intento(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Mutación: quitar `_mark_past_cancellation` de `_finish_failure`."""
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    renew, renewed = _renew_false_and_signal()
    monkeypatch.setattr(worker, "_renew_lease", renew)
    engine = _RecordingEngine()
    engine.connection = _WaitingConnection(renewed)
    attempt_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no)
    attempt_dir.mkdir(parents=True)
    source = _FakeAudioSource(error=AudioSourceError("x", failure_class=FailureClass.NOT_FOUND))

    with caplog.at_level(logging.WARNING):
        await asyncio.wait_for(_make_worker(engine, source, tmp_path).run_once(), timeout=5)

    assert engine.has_call("bytes_done = :bytes_done")
    assert not attempt_dir.exists()
    assert _LEASE_LOST_LOG not in caplog.text


async def test_lease_perdida_durante_la_adquisicion_borra_solo_su_temporal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mutación: quitar la purga del `finally` de `_process_claimed_job`."""
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    monkeypatch.setattr(worker, "_renew_lease", AsyncMock(return_value=False))
    own_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no)
    other_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no + 1)
    for directory in (own_dir, other_dir):
        directory.mkdir(parents=True)
        (directory / "parcial.part").write_bytes(b"x")

    async def acquire_forever(request: Any, on_progress: Any = None) -> AcquiredAudio:
        await asyncio.sleep(60)
        raise AssertionError("no debía terminar sola")

    source = _FakeAudioSource(impl=acquire_forever)
    await asyncio.wait_for(
        _make_worker(_RecordingEngine(), source, tmp_path).run_once(), timeout=5
    )

    assert not own_dir.exists()
    assert (other_dir / "parcial.part").exists()


async def test_mlr02_al_cerrar_borra_solo_su_temporal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Mutación: quitar la purga del `finally` de `_process_claimed_job`.

    El latido no termina (`True`): con el de 10 ms que da `False` entraría la
    rama de cancelación y la prueba no mediría `MLR02`.
    """
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    monkeypatch.setattr(worker, "_renew_lease", AsyncMock(return_value=True))
    own_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no)
    other_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no + 1)
    for directory in (own_dir, other_dir):
        directory.mkdir(parents=True)
        (directory / "parcial.part").write_bytes(b"x")
    source = _FakeAudioSource(error=AudioSourceError("x", failure_class=FailureClass.NOT_FOUND))

    with caplog.at_level(logging.WARNING):
        await _make_worker(_engine_with([_db_error("MLR02")]), source, tmp_path).run_once()

    assert "ya no es de este worker" in caplog.text
    assert _LEASE_LOST_LOG not in caplog.text
    assert not own_dir.exists()
    assert (other_dir / "parcial.part").exists()


def _two_attempt_dirs(tmp_path: Path, claimed: Any) -> tuple[Path, Path]:
    own_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no)
    other_dir = worker.attempt_tmp_dir(tmp_path, claimed.id, claimed.attempt_no + 1)
    for directory in (own_dir, other_dir):
        directory.mkdir(parents=True)
        (directory / "parcial.part").write_bytes(b"x")
    return own_dir, other_dir


async def test_cierre_que_vuelve_false_por_fencing_purga_solo_su_temporal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Camino (a). Mutación: quitar la purga del `finally`."""
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    monkeypatch.setattr(worker, "_renew_lease", AsyncMock(return_value=True))
    monkeypatch.setattr(worker, "_run_closing_transaction", AsyncMock(return_value=False))
    own_dir, other_dir = _two_attempt_dirs(tmp_path, claimed)
    source = _FakeAudioSource(error=AudioSourceError("x", failure_class=FailureClass.NOT_FOUND))

    await _make_worker(_RecordingEngine(), source, tmp_path).run_once()

    assert not own_dir.exists()
    assert (other_dir / "parcial.part").exists()


async def test_apagado_durante_la_adquisicion_purga_solo_su_temporal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Camino (b): la cancelación se relanza y el temporal propio se borra."""
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    monkeypatch.setattr(worker, "_renew_lease", AsyncMock(return_value=True))
    own_dir, other_dir = _two_attempt_dirs(tmp_path, claimed)
    started = asyncio.Event()

    async def acquire_forever(request: Any, on_progress: Any = None) -> AcquiredAudio:
        started.set()
        await asyncio.sleep(60)
        raise AssertionError("no debía terminar sola")

    source = _FakeAudioSource(impl=acquire_forever)
    task = asyncio.create_task(_make_worker(_RecordingEngine(), source, tmp_path).run_once())
    await asyncio.wait_for(started.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)

    assert not own_dir.exists()
    assert (other_dir / "parcial.part").exists()


async def test_cierre_con_error_no_clasificado_purga_solo_su_temporal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Camino (c): el error se propaga (lo recoge el reaper) pero el temporal no queda."""
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    monkeypatch.setattr(worker, "_renew_lease", AsyncMock(return_value=True))
    monkeypatch.setattr(
        worker, "_run_closing_transaction", AsyncMock(side_effect=RuntimeError("boom"))
    )
    own_dir, other_dir = _two_attempt_dirs(tmp_path, claimed)
    source = _FakeAudioSource(error=AudioSourceError("x", failure_class=FailureClass.NOT_FOUND))

    with pytest.raises(RuntimeError, match="boom"):
        await _make_worker(_RecordingEngine(), source, tmp_path).run_once()

    assert not own_dir.exists()
    assert (other_dir / "parcial.part").exists()


async def test_lease_perdida_al_publicar_no_cancela_y_el_asset_se_publica(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mutación: quitar `_mark_past_cancellation` al principio de `_finish_success`
    (con la marca de justo antes del cierre puesta, esta prueba sigue detectándolo
    porque la cancelación llega durante `publish_audio`).
    """
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    renew, renewed = _renew_false_and_signal()
    monkeypatch.setattr(worker, "_renew_lease", renew)
    published_files: list[str] = []

    async def publish_slowly(*args: Any, **kwargs: Any) -> Any:
        await renewed.wait()
        await asyncio.sleep(0.05)
        published_files.append("publicado")
        return SimpleNamespace(asset_id=claimed.id, reused_existing_asset=False, byte_size=10)

    monkeypatch.setattr(worker, "_publication_is_cancelled", AsyncMock(return_value=False))
    monkeypatch.setattr(worker, "publish_audio", publish_slowly)
    source = _FakeAudioSource(impl=AsyncMock(return_value=AcquiredAudio(file_path=tmp_path / "x")))
    engine = _RecordingEngine()

    await asyncio.wait_for(_make_worker(engine, source, tmp_path).run_once(), timeout=5)

    assert published_files == ["publicado"]
    assert engine.has_call("melora_scheduler_report")


async def test_el_aviso_de_salud_sale_una_vez_aunque_el_cierre_se_repita(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Mutación: volver a registrar el evento dentro de `_report_to_scheduler`."""
    monkeypatch.setattr(worker, "_CLOSE_RETRY_BASE_DELAY_SECONDS", 0.0)
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed)
    monkeypatch.setattr(worker, "_renew_lease", AsyncMock(return_value=True))
    engine = _RecordingEngine()
    engine.connection = _FailsAfterReportConnection()
    source = _FakeAudioSource(error=AudioSourceError("x", failure_class=FailureClass.NOT_FOUND))

    with caplog.at_level(logging.WARNING):
        await _make_worker(engine, source, tmp_path).run_once()

    assert caplog.text.count("scheduler_health event=bot_check") == 1
