"""`acquisition_job` en la fila común (M14 QF3): job propio vivo frente a espera de cupo."""

from __future__ import annotations

import pytest

from melora.interfaces.http.track_row import (
    OwnBatchItemPhase,
    OwnJobPhase,
    RowAvailability,
    RowAvailabilityInputs,
    derive_row_availability,
    track_list_item_body,
)
from melora.catalog.availability import TrackAvailability
from tests.unit.user_state_helpers import EMPTY_USER_STATE


def _row(availability: RowAvailability, *, has_own_active_job: bool) -> dict[str, object]:
    return track_list_item_body(
        item_id="1-1",
        position=1,
        track={},
        row_availability=availability,
        playable_asset=None,
        actions=[],
        user_state=EMPTY_USER_STATE,
        has_own_active_job=has_own_active_job,
    )


def _inputs(**overrides):  # type: ignore[no-untyped-def]
    arguments = {
        "shared_availability": TrackAvailability.METADATA_ONLY,
        "has_own_pending_pick": False,
        "own_active_job_phase": None,
        "own_last_attempt_failed": False,
        "own_batch_item_phase": None,
    }
    arguments.update(overrides)
    return RowAvailabilityInputs(**arguments)


@pytest.mark.parametrize(
    "phase",
    [OwnJobPhase.MATCHING, OwnJobPhase.QUEUED, OwnJobPhase.DOWNLOADING, OwnJobPhase.NEEDS_PICK],
)
def test_una_fila_de_job_propio_vivo_es_acquisition_job(phase: OwnJobPhase) -> None:
    availability = derive_row_availability(_inputs(own_active_job_phase=phase))

    assert _row(availability, has_own_active_job=True)["acquisition_job"] is True


def test_queued_de_job_propio_es_true_y_queued_de_lote_diferido_es_false() -> None:
    own_job = derive_row_availability(_inputs(own_active_job_phase=OwnJobPhase.QUEUED))
    deferred = derive_row_availability(_inputs(own_batch_item_phase=OwnBatchItemPhase.QUEUED))

    assert own_job is RowAvailability.QUEUED
    assert deferred is RowAvailability.QUEUED
    assert _row(own_job, has_own_active_job=True)["acquisition_job"] is True
    assert _row(deferred, has_own_active_job=False)["acquisition_job"] is False


def test_el_job_de_otro_usuario_no_cuenta() -> None:
    # Sin solicitud propia el llamador pasa `has_own_active_job=False` (D-83).
    availability = derive_row_availability(_inputs())

    assert _row(availability, has_own_active_job=False)["acquisition_job"] is False


@pytest.mark.parametrize(
    "availability",
    [RowAvailability.AVAILABLE, RowAvailability.FAILED, RowAvailability.NOT_AVAILABLE],
)
def test_filas_que_no_estan_en_vuelo_nunca_son_acquisition_job(
    availability: RowAvailability,
) -> None:
    assert _row(availability, has_own_active_job=True)["acquisition_job"] is False
