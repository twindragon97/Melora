"""S4: el bucle `run_forever` con varios slots (ADR-0028 §7, spec m15 §1.5).

`_claim_jobs` y `_process_claimed_job` se sustituyen por dobles: lo que se vigila
es el reparto de lo reclamado a tareas, el `attempt_no` de cada una, la
reclamación inmediata con slots libres y la parada ordenada.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from melora.acquisition import worker
from melora.acquisition.settings import WorkerSettings
from melora.acquisition.worker import AcquisitionWorker, ClaimedJob, NothingToClaim


def _job(attempt_no: int) -> ClaimedJob:
    return ClaimedJob(
        id=uuid.uuid4(), track_id=uuid.uuid4(), variant_key="default", attempts=0,
        attempt_no=attempt_no,
    )


def _worker(slots: int) -> AcquisitionWorker:
    return AcquisitionWorker(
        engine=object(),  # type: ignore[arg-type]
        audio_source=object(),  # type: ignore[arg-type]
        settings=WorkerSettings(worker_slots=slots, job_poll_interval_seconds=0.05),
        tmp_jobs_root=None,  # type: ignore[arg-type]
    )


class _Claims:
    """Entrega las reclamaciones en orden y después la centinela vacía."""

    def __init__(self, *batches: list[ClaimedJob]) -> None:
        self._batches = list(batches)
        self.max_jobs_asked: list[int] = []

    async def __call__(self, engine: Any, *, max_jobs: int, **_: Any) -> Any:
        self.max_jobs_asked.append(max_jobs)
        if self._batches:
            return self._batches.pop(0)
        return NothingToClaim(retry_after_seconds=None)


@pytest.fixture(autouse=True)
def _no_reaper(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing_to_reap(self: Any) -> int:
        return 0

    monkeypatch.setattr(AcquisitionWorker, "reap_expired_leases", nothing_to_reap)


async def _until(predicate: Any, timeout: float = 2.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


async def test_con_tres_slots_y_tres_jobs_se_procesan_los_tres_a_la_vez(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = [_job(1), _job(1), _job(1)]
    claims = _Claims(jobs)
    monkeypatch.setattr(worker, "_claim_jobs", claims)
    started: list[uuid.UUID] = []
    release = asyncio.Event()

    async def process(self: Any, claimed: ClaimedJob) -> None:
        started.append(claimed.id)
        await release.wait()

    monkeypatch.setattr(AcquisitionWorker, "_process_claimed_job", process)
    stop = asyncio.Event()
    run = asyncio.create_task(_worker(3).run_forever(stop))
    await _until(lambda: len(started) == 3)  # los tres siguen vivos a la vez
    assert claims.max_jobs_asked[0] == 3
    stop.set()
    release.set()
    await asyncio.wait_for(run, timeout=2)


async def test_cada_tarea_lleva_el_attempt_no_de_su_reclamacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = [_job(4), _job(1), _job(7)]
    monkeypatch.setattr(worker, "_claim_jobs", _Claims(jobs))
    seen: dict[uuid.UUID, int] = {}
    release = asyncio.Event()

    async def process(self: Any, claimed: ClaimedJob) -> None:
        seen[claimed.id] = claimed.attempt_no
        await release.wait()

    monkeypatch.setattr(AcquisitionWorker, "_process_claimed_job", process)
    stop = asyncio.Event()
    run = asyncio.create_task(_worker(3).run_forever(stop))
    await _until(lambda: len(seen) == 3)
    assert seen == {job.id: job.attempt_no for job in jobs}
    stop.set()
    release.set()
    await asyncio.wait_for(run, timeout=2)


async def test_con_un_slot_libre_tras_reclamar_se_reclama_de_inmediato(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # El sondeo es 0.05 s; si el bucle durmiera entre las dos llamadas, la
    # segunda tardaría. Se mide con un sondeo largo para que no haya ambigüedad.
    claims = _Claims([_job(1)], [_job(1)])
    monkeypatch.setattr(worker, "_claim_jobs", claims)
    release = asyncio.Event()

    async def process(self: Any, claimed: ClaimedJob) -> None:
        await release.wait()

    monkeypatch.setattr(AcquisitionWorker, "_process_claimed_job", process)
    slow_poll = AcquisitionWorker(
        engine=object(),  # type: ignore[arg-type]
        audio_source=object(),  # type: ignore[arg-type]
        settings=WorkerSettings(worker_slots=3, job_poll_interval_seconds=60.0),
        tmp_jobs_root=None,  # type: ignore[arg-type]
    )
    stop = asyncio.Event()
    run = asyncio.create_task(slow_poll.run_forever(stop))
    await _until(lambda: len(claims.max_jobs_asked) >= 3, timeout=1.0)
    assert claims.max_jobs_asked[:3] == [3, 2, 1]
    stop.set()
    release.set()
    await asyncio.wait_for(run, timeout=2)


async def test_un_slot_que_termina_se_vuelve_a_ofrecer_sin_esperar_al_sondeo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claims = _Claims([_job(1)])
    monkeypatch.setattr(worker, "_claim_jobs", claims)

    async def process(self: Any, claimed: ClaimedJob) -> None:
        return None

    monkeypatch.setattr(AcquisitionWorker, "_process_claimed_job", process)
    one_slot_slow = AcquisitionWorker(
        engine=object(),  # type: ignore[arg-type]
        audio_source=object(),  # type: ignore[arg-type]
        settings=WorkerSettings(worker_slots=1, job_poll_interval_seconds=60.0),
        tmp_jobs_root=None,  # type: ignore[arg-type]
    )
    stop = asyncio.Event()
    run = asyncio.create_task(one_slot_slow.run_forever(stop))
    await _until(lambda: len(claims.max_jobs_asked) >= 2, timeout=1.0)
    stop.set()
    await asyncio.wait_for(run, timeout=2)


async def test_la_parada_espera_a_los_jobs_en_curso_y_no_deja_tareas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "_claim_jobs", _Claims([_job(1), _job(1)]))
    finished: list[int] = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def process(self: Any, claimed: ClaimedJob) -> None:
        started.set()
        await release.wait()
        finished.append(1)

    monkeypatch.setattr(AcquisitionWorker, "_process_claimed_job", process)
    before = asyncio.all_tasks()
    stop = asyncio.Event()
    run = asyncio.create_task(_worker(2).run_forever(stop))
    await asyncio.wait_for(started.wait(), timeout=2)
    stop.set()
    await asyncio.sleep(0.05)
    assert not run.done()  # sigue esperando a los jobs, como el slot único
    release.set()
    await asyncio.wait_for(run, timeout=2)
    assert finished == [1, 1]
    assert asyncio.all_tasks() - before == set()


async def test_cancelar_el_bucle_cancela_las_tareas_en_curso(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "_claim_jobs", _Claims([_job(1), _job(1)]))
    cancelled: list[int] = []
    started = asyncio.Event()

    async def process(self: Any, claimed: ClaimedJob) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(1)
            raise

    monkeypatch.setattr(AcquisitionWorker, "_process_claimed_job", process)
    before = asyncio.all_tasks()
    run = asyncio.create_task(_worker(2).run_forever(asyncio.Event()))
    await asyncio.wait_for(started.wait(), timeout=2)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    assert cancelled == [1, 1]
    assert asyncio.all_tasks() - before == set()


async def test_un_job_que_falla_sin_clasificar_no_tumba_el_bucle_ni_a_los_otros_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken, healthy = _job(1), _job(1)
    monkeypatch.setattr(worker, "_claim_jobs", _Claims([broken, healthy]))
    done: list[uuid.UUID] = []

    async def process(self: Any, claimed: ClaimedJob) -> None:
        if claimed.id == broken.id:
            raise RuntimeError("fallo imprevisto")
        done.append(claimed.id)

    monkeypatch.setattr(AcquisitionWorker, "_process_claimed_job", process)
    stop = asyncio.Event()
    run = asyncio.create_task(_worker(2).run_forever(stop))
    await _until(lambda: done == [healthy.id])
    stop.set()
    await asyncio.wait_for(run, timeout=2)
