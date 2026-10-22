"""S3a: reclamación por `melora_claim_jobs` y latido por `melora_renew_lease`.

El motor es un doble que devuelve lo que se le pide o lanza el `DBAPIError`
que se le pide: lo que se vigila es cómo traduce el worker la centinela, cada
SQLSTATE y el `False` del latido (ADR-0028 §2.3, §2.5, §7).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import DBAPIError

from melora.acquisition import worker
from melora.acquisition.settings import WorkerSettings
from melora.acquisition.worker import AcquisitionWorker, ClaimedJob, NothingToClaim

_TTL = timedelta(seconds=120)


class _Result:
    def __init__(self, row: Any) -> None:
        self._row = row

    def all(self) -> list[Any]:
        return self._row if isinstance(self._row, list) else [self._row]


class _Connection:
    def __init__(self, outcome: Any) -> None:
        self._outcome = outcome
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, stmt: Any, params: dict[str, Any]) -> _Result:
        self.calls.append((str(stmt), dict(params)))
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return _Result(self._outcome)


class _Begin:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    async def __aenter__(self) -> _Connection:
        return self._connection

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _Engine:
    def __init__(self, outcome: Any) -> None:
        self.connection = _Connection(outcome)

    def begin(self) -> _Begin:
        return _Begin(self.connection)


def _row(*, job_id: uuid.UUID | None, retry_after_ms: int | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        job_id=job_id,
        track_id=uuid.uuid4() if job_id else None,
        variant_key="default" if job_id else None,
        attempts=2 if job_id else None,
        attempt_no=3 if job_id else None,
        retry_after_ms=retry_after_ms,
    )


def _db_error(sqlstate: str) -> DBAPIError:
    return DBAPIError("SELECT ...", {}, SimpleNamespace(sqlstate=sqlstate))


async def _claim(outcome: Any) -> tuple[ClaimedJob | NothingToClaim, _Engine]:
    engine = _Engine(outcome)
    result = await worker._claim_next_job(engine, worker_id="w1", lease_ttl=_TTL)  # type: ignore[arg-type]
    return result, engine


async def test_reclamacion_buena_lleva_el_attempt_no_y_llama_a_la_funcion() -> None:
    job_id = uuid.uuid4()
    result, engine = await _claim(_row(job_id=job_id))
    assert isinstance(result, ClaimedJob)
    assert (result.id, result.attempts, result.attempt_no) == (job_id, 2, 3)
    sql, params = engine.connection.calls[0]
    assert "melora_claim_jobs" in sql
    assert params == {"worker_id": "w1", "max_jobs": 1, "lease_ttl": _TTL}


async def test_claim_jobs_devuelve_una_reclamacion_por_fila_y_pide_los_slots_libres() -> None:
    rows = [_row(job_id=uuid.uuid4()) for _ in range(3)]
    for index, row in enumerate(rows):
        row.attempt_no = index + 1
    engine = _Engine(rows)
    result = await worker._claim_jobs(
        engine, worker_id="w1", lease_ttl=_TTL, max_jobs=3  # type: ignore[arg-type]
    )
    assert isinstance(result, list)
    assert [(c.id, c.attempt_no) for c in result] == [(r.job_id, r.attempt_no) for r in rows]
    assert engine.connection.calls[0][1]["max_jobs"] == 3


async def test_centinela_con_retry_after_conserva_la_espera_en_segundos() -> None:
    result, _ = await _claim(_row(job_id=None, retry_after_ms=1500))
    assert result == NothingToClaim(retry_after_seconds=1.5)


async def test_centinela_sin_retry_after_es_pausa_del_admin_y_usa_el_sondeo() -> None:
    result, _ = await _claim(_row(job_id=None, retry_after_ms=None))
    assert result == NothingToClaim(retry_after_seconds=None)


@pytest.mark.parametrize("sqlstate", ["55P03", "40P01"])
async def test_lock_timeout_y_deadlock_son_vacio_y_no_se_registran(
    sqlstate: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger=worker.logger.name):
        result, _ = await _claim(_db_error(sqlstate))
    assert result == NothingToClaim(retry_after_seconds=None)
    assert caplog.records == []


async def test_mlr09_se_registra_como_error_y_es_vacio(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger=worker.logger.name):
        result, _ = await _claim(_db_error("MLR09"))
    assert result == NothingToClaim(retry_after_seconds=None)
    assert [r.levelno for r in caplog.records] == [logging.ERROR]


async def test_otro_sqlstate_se_propaga() -> None:
    with pytest.raises(DBAPIError):
        await _claim(_db_error("08006"))


async def _wait_after(monkeypatch: pytest.MonkeyPatch, claim: NothingToClaim) -> float | None:
    monkeypatch.setattr(worker, "_claim_next_job", AsyncMock(return_value=claim))
    w = AcquisitionWorker(
        engine=object(),  # type: ignore[arg-type]
        audio_source=object(),  # type: ignore[arg-type]
        settings=WorkerSettings(job_poll_interval_seconds=5.0),
        tmp_jobs_root=None,  # type: ignore[arg-type]
    )
    return await w._claim_and_process()


async def test_la_espera_es_el_minimo_entre_la_centinela_y_el_sondeo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await _wait_after(monkeypatch, NothingToClaim(1.5)) == 1.5
    assert await _wait_after(monkeypatch, NothingToClaim(60.0)) == 5.0
    assert await _wait_after(monkeypatch, NothingToClaim(None)) == 5.0


async def test_latido_que_devuelve_false_deja_de_renovar_sin_tratarlo_como_fallo(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    renew = AsyncMock(return_value=False)
    monkeypatch.setattr(worker, "_renew_lease", renew)
    w = AcquisitionWorker(
        engine=object(),  # type: ignore[arg-type]
        audio_source=object(),  # type: ignore[arg-type]
        settings=WorkerSettings(heartbeat_interval_seconds=0.01),
        tmp_jobs_root=None,  # type: ignore[arg-type]
    )
    job_id = uuid.uuid4()
    with caplog.at_level(logging.DEBUG, logger=worker.logger.name):
        await asyncio.wait_for(w._heartbeat_loop(job_id, 4), timeout=2)
    assert renew.await_count == 1
    assert renew.await_args.kwargs["attempt_no"] == 4
    assert all(r.exc_info is None for r in caplog.records)


async def test_renew_lease_devuelve_el_booleano_de_la_funcion() -> None:
    class _ScalarConnection:
        def __init__(self, value: Any) -> None:
            self.value = value
            self.params: dict[str, Any] = {}

        async def scalar(self, stmt: Any, params: dict[str, Any]) -> Any:
            assert "melora_renew_lease" in str(stmt)
            self.params = params
            return self.value

    for value in (True, False):
        connection = _ScalarConnection(value)
        engine = SimpleNamespace(begin=lambda c=connection: _Begin(c))  # type: ignore[arg-type]
        got = await worker._renew_lease(
            engine, job_id=uuid.uuid4(), attempt_no=2, worker_id="w1", lease_ttl=_TTL  # type: ignore[arg-type]
        )
        assert got is value
        assert connection.params["attempt_no"] == 2
