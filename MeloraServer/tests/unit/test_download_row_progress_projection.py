"""Proyección del progreso en memoria sobre una fila de `view=rows` (M19 S7a1, SA-1)."""

from __future__ import annotations

import uuid

from melora.acquisition.models import JobPhase, JobState, RequesterState
from melora.acquisition.store import OwnDownloadSnapshot
from melora.interfaces.http.download_rows import DownloadRow, DownloadRowState
from melora.interfaces.http.routes.downloads import (
    _download_list_row_body,
    project_row_progress,
)
from melora.realtime.listener import ProgressNotice

JOB_ID = uuid.uuid4()


def _row(
    *,
    job_state: JobState = JobState.DOWNLOADING,
    row_state: DownloadRowState = DownloadRowState.DOWNLOADING,
    bytes_done: int = 100,
    bytes_total: int | None = 1000,
) -> DownloadRow:
    job = OwnDownloadSnapshot(
        job_id=JOB_ID,
        track_id=uuid.uuid4(),
        variant_key="v",
        state=job_state,
        phase=JobPhase.FETCHING,
        bytes_done=bytes_done,
        bytes_total=bytes_total,
        failure_reason=None,
        requester_state=RequesterState.ACTIVE,
    )
    return DownloadRow(
        row_state=row_state,
        track_id=job.track_id,
        variant_key="v",
        external_video_id=None,
        display_snapshot=None,
        job=job,
        resolution_id=None,
        failure_reason=None,
        failure_class=None,
    )


def _notice(
    *,
    attempt_no: int = 2,
    seq: int = 7,
    bytes_done: int = 500,
    bytes_total: int | None = 1000,
    phase: JobPhase = JobPhase.POSTPROCESSING,
) -> ProgressNotice:
    return ProgressNotice(
        job_id=JOB_ID,
        attempt_no=attempt_no,
        seq=seq,
        bytes_done=bytes_done,
        bytes_total=bytes_total,
        phase=phase,
    )


def test_aviso_del_intento_actual_manda() -> None:
    progress = project_row_progress(_row(), current_attempt=2, notice=_notice())

    assert progress is not None
    assert (progress.bytes_done, progress.bytes_total, progress.percent) == (500, 1000, 50.0)
    assert progress.phase == "postprocessing"
    assert (progress.attempt, progress.progress_seq) == (2, 7)


def test_intento_distinto_usa_lo_persistido_sin_seq() -> None:
    progress = project_row_progress(_row(), current_attempt=3, notice=_notice(attempt_no=2))

    assert progress is not None
    assert (progress.bytes_done, progress.percent, progress.phase) == (100, 10.0, "fetching")
    assert (progress.attempt, progress.progress_seq) == (3, None)


def test_sin_aviso_usa_lo_persistido() -> None:
    progress = project_row_progress(_row(), current_attempt=1, notice=None)

    assert progress is not None
    assert progress.bytes_done == 100
    assert (progress.attempt, progress.progress_seq) == (1, None)


def test_job_no_downloading_en_la_base_ignora_el_aviso() -> None:
    row = _row(job_state=JobState.QUEUED)

    progress = project_row_progress(row, current_attempt=2, notice=_notice())

    assert progress is not None
    assert progress.bytes_done == 100
    assert progress.progress_seq is None


def test_sin_intento_en_la_base_ignora_el_aviso() -> None:
    progress = project_row_progress(_row(), current_attempt=None, notice=_notice())

    assert progress is not None
    assert progress.bytes_done == 100
    assert (progress.attempt, progress.progress_seq) == (None, None)


def test_fila_no_downloading_no_tiene_progreso_de_memoria() -> None:
    row = _row(job_state=JobState.QUEUED, row_state=DownloadRowState.QUEUED)

    assert project_row_progress(row, current_attempt=2, notice=_notice()) is None


def test_bytes_por_encima_del_total_se_recortan() -> None:
    progress = project_row_progress(
        _row(), current_attempt=2, notice=_notice(bytes_done=10_000_000, bytes_total=1000)
    )

    assert progress is not None
    assert (progress.bytes_done, progress.percent) == (1000, 100.0)


def test_bytes_recortados_al_total_persistido_si_el_aviso_no_trae_total() -> None:
    progress = project_row_progress(
        _row(bytes_total=1000), current_attempt=2, notice=_notice(bytes_done=5000, bytes_total=None)
    )

    assert progress is not None
    assert (progress.bytes_total, progress.bytes_done) == (1000, 1000)


def test_bytes_nunca_bajan_de_lo_persistido() -> None:
    progress = project_row_progress(
        _row(bytes_done=800), current_attempt=2, notice=_notice(bytes_done=10)
    )

    assert progress is not None
    assert (progress.bytes_done, progress.percent) == (800, 80.0)


def test_sin_total_no_hay_percent() -> None:
    progress = project_row_progress(
        _row(bytes_total=None), current_attempt=2, notice=_notice(bytes_total=None)
    )

    assert progress is not None
    assert progress.percent is None
    assert progress.bytes_done == 500


def test_el_cuerpo_lleva_attempt_y_progress_seq() -> None:
    row = _row()
    progress = project_row_progress(row, current_attempt=2, notice=_notice())

    body = _download_list_row_body(row, {}, progress)

    assert (body["attempt"], body["progress_seq"], body["bytes_done"]) == (2, 7, 500)


def test_el_cuerpo_fuera_de_downloading_lleva_null() -> None:
    row = _row(job_state=JobState.QUEUED, row_state=DownloadRowState.QUEUED)

    body = _download_list_row_body(row, {}, None)

    assert body["attempt"] is None
    assert body["progress_seq"] is None
