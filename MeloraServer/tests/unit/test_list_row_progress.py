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
from melora.acquisition.store import OwnActiveJob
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
def current_attempt(monkeypatch: pytest.MonkeyPatch) -> dict[uuid.UUID, int]:
    attempts: dict[uuid.UUID, int] = {_JOB_ID: 1}

    async def fake_read_current_attempts(connection, *, job_ids):  # type: ignore[no-untyped-def]
        return {job_id: attempts[job_id] for job_id in job_ids if job_id in attempts}

    monkeypatch.setattr(module.store, "read_current_attempts", fake_read_current_attempts)
    return attempts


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


def test_progress_cache_of_lee_app_state_y_tolera_su_ausencia() -> None:
    app = FastAPI()
    request = Request({"type": "http", "app": app, "headers": []})
    assert progress_cache_of(request) is None

    cache = ProgressCache()
    app.state.realtime = SimpleNamespace(progress_cache=cache)
    assert progress_cache_of(request) is cache
