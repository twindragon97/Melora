"""Progreso de memoria y fase en las filas de las listas (M19 S7a2).

Las reglas SA-1 son las de `view=rows` (`test_download_row_progress_projection`);
aquí sólo se comprueba que las filas de las listas pasan por ellas.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request

from melora.acquisition import progress_projection as module
from melora.acquisition.models import JobPhase, JobState, OwnJobProgress
from melora.acquisition.progress_projection import live_progress_of_own_jobs
from melora.acquisition.store import JobAttempts, OwnActiveJob
from melora.interfaces.http.progress_cache_access import progress_cache_of
from melora.realtime.listener import ProgressNotice
from melora.realtime.progress_cache import ProgressCache

_JOB_ID = uuid.uuid4()
_TRACK_ID = uuid.uuid4()


def _job(state: JobState = JobState.DOWNLOADING) -> OwnActiveJob:
    return OwnActiveJob(
        job_id=_JOB_ID,
        state=state,
        phase=JobPhase.FETCHING,
        progress=OwnJobProgress(bytes_done=100, bytes_total=1000),
    )


def _notice(*, attempt_no: int = 1, bytes_done: int = 600, bytes_total: int | None = 1000):
    return ProgressNotice(
        job_id=_JOB_ID,
        attempt_no=attempt_no,
        seq=5,
        bytes_done=bytes_done,
        bytes_total=bytes_total,
        phase=JobPhase.INGESTING,
    )


@pytest.fixture
def attempt_snapshots(monkeypatch: pytest.MonkeyPatch) -> dict[uuid.UUID, JobAttempts]:
    """Lo que la base devuelve como intentos del job; el test lo escribe."""
    snapshots: dict[uuid.UUID, JobAttempts] = {_JOB_ID: JobAttempts(latest=1, open=1)}

    async def fake_read_job_attempts(connection, *, job_ids):  # type: ignore[no-untyped-def]
        return {job_id: snapshots[job_id] for job_id in job_ids if job_id in snapshots}

    monkeypatch.setattr(module.store, "read_job_attempts", fake_read_job_attempts)
    return snapshots


class _AttemptView:
    """Atajo `current_attempt[_JOB_ID] = n`: intento `n`, abierto."""

    def __init__(self, snapshots: dict[uuid.UUID, JobAttempts]) -> None:
        self._snapshots = snapshots

    def __setitem__(self, job_id: uuid.UUID, attempt: int) -> None:
        self._snapshots[job_id] = JobAttempts(latest=attempt, open=attempt)


@pytest.fixture
def current_attempt(attempt_snapshots: dict[uuid.UUID, JobAttempts]) -> _AttemptView:
    return _AttemptView(attempt_snapshots)


async def _progress(job: OwnActiveJob, cache: ProgressCache | None) -> OwnJobProgress:
    result = await live_progress_of_own_jobs(object(), {_TRACK_ID: job}, cache)  # type: ignore[arg-type]
    return result[_TRACK_ID]


async def test_aviso_del_intento_actual_gana_a_lo_persistido_y_lleva_fase_y_estado(
    current_attempt: dict[uuid.UUID, int],
) -> None:
    cache = ProgressCache()
    cache.update(_notice())

    progress = await _progress(_job(), cache)

    assert (progress.bytes_done, progress.bytes_total) == (600, 1000)
    assert (progress.phase, progress.state) == ("ingesting", "downloading")


async def test_aviso_de_otro_intento_se_ignora_y_sale_lo_persistido_con_su_fase(
    current_attempt: dict[uuid.UUID, int],
) -> None:
    current_attempt[_JOB_ID] = 2
    cache = ProgressCache()
    cache.update(_notice(attempt_no=1))

    progress = await _progress(_job(), cache)

    assert (progress.bytes_done, progress.bytes_total) == (100, 1000)
    assert (progress.phase, progress.state) == ("fetching", "downloading")


async def test_aviso_falso_se_recorta_al_total_y_no_baja_de_lo_persistido(
    current_attempt: dict[uuid.UUID, int],
) -> None:
    cache = ProgressCache()
    cache.update(_notice(bytes_done=10**12))

    assert (await _progress(_job(), cache)).bytes_done == 1000


async def test_job_fuera_de_downloading_no_usa_el_aviso_y_se_descarta_de_la_cache(
    current_attempt: dict[uuid.UUID, int],
) -> None:
    cache = ProgressCache()
    cache.update(_notice())

    progress = await _progress(_job(JobState.QUEUED), cache)

    assert progress.bytes_done == 100
    assert progress.state == "queued"
    assert cache.get(_JOB_ID) is None


async def test_sin_cache_sale_lo_persistido_con_fase(
    current_attempt: dict[uuid.UUID, int],
) -> None:
    progress = await _progress(_job(), None)

    assert (progress.bytes_done, progress.phase) == (100, "fetching")


async def test_foto_atrasada_no_borra_el_aviso_del_intento_siguiente(
    attempt_snapshots: dict[uuid.UUID, JobAttempts],
) -> None:
    # La foto ve el job `queued` con el intento 1; el worker ya emite el 2.
    attempt_snapshots[_JOB_ID] = JobAttempts(latest=1, open=None)
    cache = ProgressCache()
    cache.update(_notice(attempt_no=2))

    progress = await _progress(_job(JobState.QUEUED), cache)

    assert progress.bytes_done == 100
    assert cache.get(_JOB_ID) is not None


async def test_aviso_de_un_intento_ya_visto_en_la_foto_se_descarta_si_el_job_no_esta_downloading(
    attempt_snapshots: dict[uuid.UUID, JobAttempts],
) -> None:
    attempt_snapshots[_JOB_ID] = JobAttempts(latest=2, open=None)
    cache = ProgressCache()
    cache.update(_notice(attempt_no=2))

    await _progress(_job(JobState.QUEUED), cache)

    assert cache.get(_JOB_ID) is None


async def test_sin_intento_abierto_sale_lo_persistido_aunque_haya_aviso(
    attempt_snapshots: dict[uuid.UUID, JobAttempts],
) -> None:
    # Entre el claim y el INSERT del intento nuevo: el anterior ya está cerrado.
    attempt_snapshots[_JOB_ID] = JobAttempts(latest=1, open=None)
    cache = ProgressCache()
    cache.update(_notice(attempt_no=1))

    progress = await _progress(_job(), cache)

    assert (progress.bytes_done, progress.phase) == (100, "fetching")


async def test_con_la_cache_vacia_no_se_consultan_los_intentos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def must_not_be_called(connection, *, job_ids):  # type: ignore[no-untyped-def]
        raise AssertionError("no debía consultar intentos")

    monkeypatch.setattr(module.store, "read_job_attempts", must_not_be_called)

    progress = await _progress(_job(), ProgressCache())

    assert progress.bytes_done == 100


async def test_job_validating_no_usa_el_aviso(
    current_attempt: dict[uuid.UUID, int],
) -> None:
    cache = ProgressCache()
    cache.update(_notice())

    progress = await _progress(_job(JobState.VALIDATING), cache)

    assert (progress.bytes_done, progress.state) == (100, "validating")


def test_progress_cache_of_lee_app_state_y_tolera_su_ausencia() -> None:
    app = FastAPI()
    request = Request({"type": "http", "app": app, "headers": []})
    assert progress_cache_of(request) is None

    cache = ProgressCache()
    app.state.realtime = SimpleNamespace(progress_cache=cache)
    assert progress_cache_of(request) is cache
