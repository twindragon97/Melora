"""M15 F7 (R2-M2): la transacción de cierre se repite ante `55P03`, `40P01` y
`57014`, entera y en una transacción nueva; `MLR02` y el resto no se repiten.

Sin ello el resultado del intento se perdía (la lease vence y el reaper
reencola). Se vigila lo que decide el worker, no el SQL de la función.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import DBAPIError

from melora.acquisition import worker
from melora.acquisition.models import FailureClass
from melora.acquisition.worker import AcquisitionWorker
from melora.providers.audio_source import AcquiredAudio, AudioSourceError
from tests.unit.test_acquisition_worker import (
    _WORKER_SETTINGS,
    _claimed,
    _FakeAudioSource,
    _no_jitter,
    _patch_claim_and_input,
    _RecordingConnection,
    _RecordingEngine,
)

pytestmark = pytest.mark.asyncio


def _db_error(sqlstate: str) -> DBAPIError:
    orig = type("Orig", (Exception,), {"sqlstate": sqlstate})("fallo")
    return DBAPIError("SELECT 1", {}, orig)


class _ScriptedConnection(_RecordingConnection):
    """El informe lanza, en orden, los errores de `errors`; después responde."""

    def __init__(self, errors: list[BaseException]) -> None:
        super().__init__()
        self._errors = list(errors)

    async def scalar(self, stmt: Any, params: dict[str, Any] | None = None) -> Any:
        if stmt is worker._SCHEDULER_REPORT_SQL and self._errors:
            self.calls.append((str(stmt), dict(params or {})))
            raise self._errors.pop(0)
        return await super().scalar(stmt, params)


def _engine_with(errors: list[BaseException]) -> _RecordingEngine:
    engine = _RecordingEngine()
    engine.connection = _ScriptedConnection(errors)
    return engine


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "_CLOSE_RETRY_BASE_DELAY_SECONDS", 0.0)


def _count(engine: _RecordingEngine, substring: str) -> int:
    return sum(substring in sql for sql, _ in engine.connection.calls)


async def _run_path(
    path: str, engine: _RecordingEngine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    claimed = _claimed()
    _patch_claim_and_input(monkeypatch, claimed, is_cancel_requested=(path == "cancelled"))
    if path == "success":
        monkeypatch.setattr(
            worker,
            "publish_audio",
            AsyncMock(
                return_value=SimpleNamespace(
                    asset_id=claimed.id, reused_existing_asset=False, byte_size=10
                )
            ),
        )
        source = _FakeAudioSource(impl=AsyncMock(return_value=AcquiredAudio(file_path=tmp_path / "x")))
    elif path == "failure":
        source = _FakeAudioSource(error=AudioSourceError("x", failure_class=FailureClass.NOT_FOUND))
    else:
        source = _FakeAudioSource()
    w = AcquisitionWorker(
        engine=engine,
        audio_source=source,
        settings=_WORKER_SETTINGS,
        tmp_jobs_root=tmp_path,
        random_unit=_no_jitter,
    )
    await w.run_once()


_PATHS = ["success", "failure", "cancelled"]


@pytest.mark.parametrize("path", _PATHS)
@pytest.mark.parametrize("sqlstate", ["55P03", "40P01", "57014"])
async def test_un_error_transitorio_se_repite_y_el_cierre_se_hace_una_vez(
    path: str, sqlstate: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mutación: quitar el bucle de `_run_closing_transaction` (un solo intento)."""
    engine = _engine_with([_db_error(sqlstate)])

    await _run_path(path, engine, monkeypatch, tmp_path)

    assert _count(engine, "melora_scheduler_report") == 2
    assert _count(engine, "bytes_done = :bytes_done") == 1


@pytest.mark.parametrize("path", _PATHS)
async def test_tres_fallos_transitorios_propagan_el_error(
    path: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _engine_with([_db_error("55P03") for _ in range(worker._CLOSE_MAX_ATTEMPTS)])

    with pytest.raises(DBAPIError):
        await _run_path(path, engine, monkeypatch, tmp_path)

    assert _count(engine, "melora_scheduler_report") == worker._CLOSE_MAX_ATTEMPTS
    assert _count(engine, "bytes_done = :bytes_done") == 0


@pytest.mark.parametrize("path", _PATHS)
async def test_mlr02_no_se_repite(
    path: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _engine_with([_db_error("MLR02")])

    await _run_path(path, engine, monkeypatch, tmp_path)

    assert _count(engine, "melora_scheduler_report") == 1
    assert _count(engine, "bytes_done = :bytes_done") == 0


async def test_otro_sqlstate_no_se_repite(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _engine_with([_db_error("XX000")])

    with pytest.raises(DBAPIError):
        await _run_path("failure", engine, monkeypatch, tmp_path)

    assert _count(engine, "melora_scheduler_report") == 1
