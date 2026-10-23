"""Proyección D-233 «Paused by you» en filas y `reprioritize_own` (M15 S7b1)."""

from __future__ import annotations

import uuid

import pytest

from melora.acquisition import queue_rotation
from melora.acquisition.models import (
    MATCHING_DEFERRED_REASONS,
    BulkDeferredReason,
    JobPhase,
    JobState,
    OwnJobProgress,
    RequesterState,
    is_paused_by_you,
)
from melora.acquisition.store import OwnActiveJob, OwnDownloadSnapshot
from melora.identity.permissions import Permission
from melora.interfaces.http.download_rows import DownloadRowState, merge_download_rows
from melora.interfaces.http.routes.downloads import (
    _download_body,
    _download_list_row_body,
    project_row_progress,
)
from melora.interfaces.http.track_row import (
    OwnBatchItemPhase,
    OwnJobPhase,
    RowAvailability,
    available_actions,
    can_reprioritize_own,
    own_batch_item_phase,
    own_job_phase,
)
from melora.realtime.listener import ProgressNotice

JOB_ID = uuid.uuid4()
TRACK_ID = uuid.uuid4()


def _snapshot(
    state: JobState,
    *,
    requester_state: RequesterState = RequesterState.PAUSED,
    phase: JobPhase | None = None,
    bytes_done: int = 0,
    bytes_total: int | None = None,
    failure_reason: str | None = None,
) -> OwnDownloadSnapshot:
    return OwnDownloadSnapshot(
        job_id=JOB_ID,
        track_id=TRACK_ID,
        variant_key="v",
        state=state,
        phase=phase,
        bytes_done=bytes_done,
        bytes_total=bytes_total,
        failure_reason=failure_reason,
        requester_state=requester_state,
    )


def _notice() -> ProgressNotice:
    return ProgressNotice(
        job_id=JOB_ID,
        attempt_no=2,
        seq=7,
        bytes_done=500,
        bytes_total=1000,
        phase=JobPhase.POSTPROCESSING,
    )


def _list_row_body(snapshot: OwnDownloadSnapshot) -> dict[str, object]:
    (row,) = merge_download_rows(
        live_jobs=[snapshot], batch_items=[], open_picks=[], failed_jobs=[]
    )
    # Con aviso de progreso en memoria e intento abierto: lo peor que podría filtrar.
    progress = project_row_progress(row, current_attempt=2, notice=_notice())
    return _download_list_row_body(row, {}, progress)


def _real_job_states() -> list[OwnDownloadSnapshot]:
    return [
        _snapshot(JobState.QUEUED),
        _snapshot(JobState.QUEUED, bytes_done=40, bytes_total=90, failure_reason="boom"),
        _snapshot(
            JobState.DOWNLOADING, phase=JobPhase.FETCHING, bytes_done=100, bytes_total=1000
        ),
        _snapshot(
            JobState.VALIDATING, phase=JobPhase.POSTPROCESSING, bytes_done=1000, bytes_total=1000
        ),
    ]


def test_la_fila_pausada_es_identica_sea_cual_sea_el_estado_real_del_job() -> None:
    bodies = [_list_row_body(snapshot) for snapshot in _real_job_states()]

    for body in bodies[1:]:
        assert body == bodies[0]
    reference = bodies[0]
    assert reference["row_state"] == "queued"
    assert reference["state"] == "queued"
    for key in ("phase", "bytes_total", "percent", "attempt", "progress_seq", "failure_reason"):
        assert reference[key] is None, key
    assert reference["bytes_done"] == 0


def test_sin_pausa_el_job_descargando_sigue_viendose_descargando() -> None:
    # Control: sin esto la prueba de identidad pasaría con una fila siempre `queued`.
    active = _snapshot(
        JobState.DOWNLOADING,
        requester_state=RequesterState.ACTIVE,
        phase=JobPhase.FETCHING,
        bytes_done=100,
        bytes_total=1000,
    )
    body = _list_row_body(active)

    assert body["row_state"] == "downloading"
    assert body["phase"] == "postprocessing"
    assert body["progress_seq"] == 7


@pytest.mark.parametrize("snapshot", _real_job_states())
def test_el_cuerpo_heredado_tampoco_distingue_el_estado_real(
    snapshot: OwnDownloadSnapshot,
) -> None:
    assert _download_body(snapshot) == _download_body(_snapshot(JobState.QUEUED))


def test_el_orden_de_las_filas_no_depende_del_estado_real_del_job() -> None:
    other_track = uuid.uuid4()

    def order(first_state: JobState) -> list[tuple[object, DownloadRowState]]:
        first = _snapshot(first_state)
        second = OwnDownloadSnapshot(
            job_id=uuid.uuid4(),
            track_id=other_track,
            variant_key="v",
            state=JobState.QUEUED,
            phase=None,
            bytes_done=0,
            bytes_total=None,
            failure_reason=None,
            requester_state=RequesterState.ACTIVE,
        )
        rows = merge_download_rows(
            live_jobs=[first, second], batch_items=[], open_picks=[], failed_jobs=[]
        )
        return [(row.track_id, row.row_state) for row in rows]

    assert order(JobState.QUEUED) == order(JobState.DOWNLOADING)
    assert order(JobState.DOWNLOADING)[0][1] is DownloadRowState.QUEUED


def test_solo_los_tres_estados_no_terminales_se_proyectan_como_pausados() -> None:
    for state in (JobState.AVAILABLE, JobState.FAILED, JobState.CANCELLED):
        assert not is_paused_by_you(RequesterState.PAUSED, state)
    for state in (JobState.QUEUED, JobState.DOWNLOADING, JobState.VALIDATING):
        assert is_paused_by_you(RequesterState.PAUSED, state)
        assert not is_paused_by_you(RequesterState.ACTIVE, state)


@pytest.mark.parametrize("real_state", [JobState.QUEUED, JobState.DOWNLOADING, JobState.VALIDATING])
def test_la_fila_de_lista_pausada_se_ve_en_cola(real_state: JobState) -> None:
    job = OwnActiveJob(
        job_id=JOB_ID,
        state=real_state,
        phase=JobPhase.FETCHING,
        progress=OwnJobProgress(bytes_done=100, bytes_total=1000),
        requester_state=RequesterState.PAUSED,
        is_rotatable=False,
    )

    assert job.visible_state is JobState.QUEUED
    assert own_job_phase(job.visible_state) is OwnJobPhase.QUEUED


def test_la_fila_de_lista_activa_conserva_su_estado() -> None:
    job = OwnActiveJob(
        job_id=JOB_ID,
        state=JobState.DOWNLOADING,
        phase=None,
        progress=OwnJobProgress(bytes_done=0, bytes_total=None),
    )

    assert job.visible_state is JobState.DOWNLOADING


# --- reprioritize_own ---------------------------------------------------------


def _can(
    availability: RowAvailability = RowAvailability.QUEUED,
    *,
    job_phase: OwnJobPhase | None = OwnJobPhase.QUEUED,
    rotatable: bool = True,
    batch_phase: OwnBatchItemPhase | None = None,
) -> bool:
    return can_reprioritize_own(
        availability,
        own_active_job_phase=job_phase,
        own_job_is_rotatable=rotatable,
        own_batch_item_phase=batch_phase,
    )


def test_reprioritize_own_en_job_en_cola_con_lote_no_suelto_y_solicitud_activa() -> None:
    assert _can() is True


def test_reprioritize_own_no_sale_si_el_job_no_es_rotable() -> None:
    # Suelta, sin lote o «Paused by you»: el dato `is_rotatable` lo resuelve la consulta.
    assert _can(rotatable=False) is False


@pytest.mark.parametrize(
    "availability",
    [
        RowAvailability.NOT_AVAILABLE,
        RowAvailability.MATCHING,
        RowAvailability.NEEDS_PICK,
        RowAvailability.DOWNLOADING,
        RowAvailability.FAILED,
        RowAvailability.AVAILABLE,
    ],
)
def test_reprioritize_own_solo_en_filas_en_cola(availability: RowAvailability) -> None:
    assert _can(availability) is False


def test_reprioritize_own_en_item_diferido_en_cola_sin_job() -> None:
    assert _can(job_phase=None, rotatable=False, batch_phase=OwnBatchItemPhase.QUEUED) is True


@pytest.mark.parametrize(
    "batch_phase", [None, OwnBatchItemPhase.MATCHING, OwnBatchItemPhase.FAILED]
)
def test_reprioritize_own_no_sale_en_diferido_que_no_esta_en_cola(
    batch_phase: OwnBatchItemPhase | None,
) -> None:
    assert _can(job_phase=None, rotatable=False, batch_phase=batch_phase) is False


def test_available_actions_falla_cerrado_sin_la_bandera() -> None:
    permissions = frozenset({Permission.DOWNLOADS_MANAGE_OWN})

    sin_bandera = available_actions(RowAvailability.QUEUED, permissions=permissions)
    con_bandera = available_actions(
        RowAvailability.QUEUED, permissions=permissions, can_reprioritize_own=True
    )
    sin_permiso = available_actions(
        RowAvailability.QUEUED, permissions=frozenset(), can_reprioritize_own=True
    )

    assert "reprioritize_own" not in sin_bandera
    assert "reprioritize_own" in con_bandera
    assert "reprioritize_own" not in sin_permiso


# --- fuente única de los diferidos `matching` ------------------------------------


@pytest.mark.parametrize("reason", list(BulkDeferredReason))
def test_cada_motivo_diferido_se_proyecta_segun_la_fuente_unica(
    reason: BulkDeferredReason,
) -> None:
    phase = own_batch_item_phase("deferred", reason.value)

    expected = (
        OwnBatchItemPhase.MATCHING
        if reason in MATCHING_DEFERRED_REASONS
        else OwnBatchItemPhase.QUEUED
    )
    assert phase is expected


def test_la_rotacion_usa_la_misma_fuente_que_la_proyeccion() -> None:
    assert not hasattr(queue_rotation, "_MATCHING_DEFERRED_REASONS")
    assert queue_rotation.MATCHING_DEFERRED_REASONS is MATCHING_DEFERRED_REASONS
