"""M16 S2: velocidad y ETA en la proyección, la caché y las salidas de lista."""

from __future__ import annotations

import uuid

import pytest

from melora.acquisition.models import JobPhase, JobState, OwnJobProgress, RequesterState
from melora.acquisition.progress_projection import (
    SPEED_STALE_S,
    eta_seconds,
    live_progress_of_own_jobs,
    project_job_progress,
)
from melora.acquisition.store import JobAttempts, OwnActiveJob, OwnDownloadSnapshot
from melora.interfaces.http.download_rows import merge_download_rows
from melora.interfaces.http.routes.downloads import _download_list_row_body, project_row_progress
from melora.interfaces.http.track_row import RowAvailability, download_progress_body
from melora.realtime.listener import ProgressNotice
from melora.realtime.progress_cache import ProgressCache

JOB = uuid.UUID(int=7)
TRACK = uuid.UUID(int=8)


def _notice(
    *,
    speed_bps: int | None = 100,
    done: int = 250,
    total: int | None = 1000,
    phase: JobPhase = JobPhase.FETCHING,
    seq: int = 1,
) -> ProgressNotice:
    return ProgressNotice(
        job_id=JOB,
        attempt_no=1,
        seq=seq,
        bytes_done=done,
        bytes_total=total,
        phase=phase,
        speed_bps=speed_bps,
    )


def _project(notice: ProgressNotice | None, **overrides):
    arguments = {
        "state": JobState.DOWNLOADING,
        "bytes_done": 0,
        "bytes_total": None,
        "phase": JobPhase.FETCHING,
        "current_attempt": 1,
        "notice": notice,
    }
    arguments.update(overrides)
    return project_job_progress(**arguments)


@pytest.mark.parametrize(
    ("done", "total", "speed", "expected"),
    [
        (250, 1000, 100, 8),  # 7.5 sube
        (999, 1000, 1000, 1),  # 0.001 sube a 1
        (1000, 1000, 100, 0),
        (0, 1000, 1000, 1),  # exacto
        (250, None, 100, None),
        (250, 0, 100, None),
        (250, 1000, None, None),
        (250, 1000, 0, None),
    ],
)
def test_eta_redondea_hacia_arriba_y_es_nula_sin_datos(done, total, speed, expected) -> None:
    result = eta_seconds(done, total, speed)
    assert result == expected
    assert result is None or type(result) is int


def test_la_proyeccion_lleva_velocidad_y_eta_en_fetching() -> None:
    progress = _project(_notice())
    assert (progress.speed_bps, progress.eta_s) == (100, 8)


def test_sin_aviso_aplicable_velocidad_y_eta_son_nulas() -> None:
    assert _project(None).speed_bps is None
    other_attempt = _project(_notice(), current_attempt=2)
    assert (other_attempt.speed_bps, other_attempt.eta_s) == (None, None)


def test_sin_bytes_total_hay_velocidad_pero_no_eta() -> None:
    progress = _project(_notice(total=None))
    assert (progress.speed_bps, progress.eta_s) == (100, None)


def test_fuera_de_fetching_no_hay_velocidad_ni_eta() -> None:
    progress = _project(_notice(phase=JobPhase.POSTPROCESSING), phase=JobPhase.POSTPROCESSING)
    assert (progress.speed_bps, progress.eta_s) == (None, None)


def test_velocidad_cero_es_cero_y_eta_nula() -> None:
    progress = _project(_notice(speed_bps=0))
    assert (progress.speed_bps, progress.eta_s) == (0, None)


def test_pausado_por_mi_con_el_job_compartido_descargando_no_ve_velocidad() -> None:
    progress = _project(_notice(), is_paused_by_me=True)
    assert (progress.speed_bps, progress.eta_s) == (None, None)


def test_la_edad_del_aviso_caduca_la_velocidad_pasados_5_segundos() -> None:
    fresh = _project(_notice(), notice_age_s=SPEED_STALE_S)
    stale = _project(_notice(), notice_age_s=SPEED_STALE_S + 0.01)
    assert fresh.speed_bps == 100
    assert (stale.speed_bps, stale.eta_s) == (None, None)
    # Los bytes y el porcentaje no caducan.
    assert (stale.bytes_done, stale.percent) == (250, 25.0)


def test_la_cache_anota_la_llegada_con_un_reloj_inyectable() -> None:
    now = [100.0]
    cache = ProgressCache(clock=lambda: now[0])
    assert cache.age_of(JOB) is None
    cache.update(_notice(seq=1))
    now[0] = 103.0
    assert cache.age_of(JOB) == pytest.approx(3.0)
    # Un aviso atrasado no se guarda y no renueva la llegada.
    assert cache.update(_notice(seq=1)) is False
    assert cache.age_of(JOB) == pytest.approx(3.0)
    cache.update(_notice(seq=2))
    assert cache.age_of(JOB) == pytest.approx(0.0)
    cache.discard(JOB)
    assert cache.age_of(JOB) is None


def test_la_velocidad_de_la_cache_caduca_con_el_reloj_falso() -> None:
    now = [0.0]
    cache = ProgressCache(clock=lambda: now[0])
    cache.update(_notice())

    def projected():
        return _project(cache.get(JOB), notice_age_s=cache.age_of(JOB))

    now[0] = 4.0
    assert projected().speed_bps == 100
    now[0] = 6.0
    assert projected().speed_bps is None


def _snapshot(requester_state: RequesterState) -> OwnDownloadSnapshot:
    return OwnDownloadSnapshot(
        job_id=JOB,
        track_id=TRACK,
        variant_key="v",
        state=JobState.DOWNLOADING,
        phase=JobPhase.FETCHING,
        bytes_done=10,
        bytes_total=1000,
        failure_reason=None,
        requester_state=requester_state,
    )


def _list_body(requester_state: RequesterState, *, age: float | None = None) -> dict:
    (row,) = merge_download_rows(
        live_jobs=[_snapshot(requester_state)], batch_items=[], open_picks=[], failed_jobs=[]
    )
    progress = project_row_progress(row, current_attempt=1, notice=_notice(), notice_age_s=age)
    return _download_list_row_body(row, {}, progress)


def test_me_downloads_lleva_velocidad_y_eta() -> None:
    body = _list_body(RequesterState.ACTIVE)
    assert (body["speed_bps"], body["eta_s"]) == (100, 8)


def test_me_downloads_caduca_la_velocidad() -> None:
    body = _list_body(RequesterState.ACTIVE, age=SPEED_STALE_S + 1)
    assert (body["speed_bps"], body["eta_s"]) == (None, None)
    assert body["bytes_done"] == 250


def test_me_downloads_pausado_por_mi_no_filtra_velocidad() -> None:
    body = _list_body(RequesterState.PAUSED)
    assert (body["speed_bps"], body["eta_s"]) == (None, None)


def test_fila_de_lista_usa_los_nombres_del_adr_0011() -> None:
    progress = OwnJobProgress(
        bytes_done=250, bytes_total=1000, phase="fetching", state="downloading",
        speed_bps=100, eta_s=8,
    )
    body = download_progress_body(RowAvailability.DOWNLOADING, progress)
    assert body["speed_bytes_per_second"] == 100
    assert body["eta_seconds"] == 8


@pytest.mark.parametrize(
    ("requester_state", "expected"),
    [(RequesterState.ACTIVE, (100, 8)), (RequesterState.PAUSED, (None, None))],
)
async def test_filas_de_lista_propias_con_pausa_propia(
    monkeypatch, requester_state, expected
) -> None:
    async def fake_attempts(connection, *, job_ids):
        return {job_id: JobAttempts(latest=1, open=1) for job_id in job_ids}

    monkeypatch.setattr(
        "melora.acquisition.progress_projection.store.read_job_attempts", fake_attempts
    )
    cache = ProgressCache()
    cache.update(_notice())
    job = OwnActiveJob(
        job_id=JOB,
        state=JobState.DOWNLOADING,
        phase=JobPhase.FETCHING,
        progress=OwnJobProgress(bytes_done=10, bytes_total=1000),
        requester_state=requester_state,
    )
    result = await live_progress_of_own_jobs(object(), {TRACK: job}, cache)  # type: ignore[arg-type]
    assert (result[TRACK].speed_bps, result[TRACK].eta_s) == expected
