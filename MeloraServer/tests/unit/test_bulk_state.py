"""`derive_bulk_state` (ADR-0005 §16.10): un caso por estado y por precedencia."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from melora.acquisition.bulk_state import ACTIVE_BULK_STATES, DerivedBulkState, derive_bulk_state
from melora.acquisition.bulk_store import BulkItemSnapshot, BulkSnapshot
from melora.acquisition.models import BulkItemState, BulkSourceKind, BulkState, JobState

_NOW = datetime(2026, 10, 20, tzinfo=UTC)


def _bulk(state: BulkState = BulkState.ACTIVE) -> BulkSnapshot:
    return BulkSnapshot(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(uuid.uuid4()),
        created_session_id=None,
        state=state,
        created_at=_NOW,
        finished_at=None,
        cancelled_at=None,
        item_count=0,
    )


def _item(state: BulkItemState, job_id: uuid.UUID | None = None) -> BulkItemSnapshot:
    return BulkItemSnapshot(
        id=uuid.uuid4(),
        bulk_id=uuid.uuid4(),
        position=0,
        track_id=uuid.uuid4(),
        variant_key="v",
        external_video_id=None,
        display_snapshot={},
        job_id=job_id,
        resolution_id=None,
        state=state,
        deferred_reason=None,
        failure_class=None,
        attempts=0,
        next_attempt_at=None,
        created_at=_NOW,
        resolved_at=None,
    )


def _derive(states, bulk=None, job_states=None, jobs=None):  # type: ignore[no-untyped-def]
    items = [_item(s, (jobs or {}).get(i)) for i, s in enumerate(states)]
    return derive_bulk_state(bulk or _bulk(), items, job_states or {})


def test_deferred_es_en_curso() -> None:
    assert _derive([BulkItemState.DEFERRED, BulkItemState.FAILED]) is DerivedBulkState.IN_PROGRESS


def test_active_con_job_no_terminal_es_en_curso() -> None:
    job = uuid.uuid4()
    state = derive_bulk_state(
        _bulk(), [_item(BulkItemState.ACTIVE, job)], {job: JobState.DOWNLOADING}
    )
    assert state is DerivedBulkState.IN_PROGRESS


def test_active_con_job_available_cuenta_como_cumplido_aunque_no_este_asentado() -> None:
    job = uuid.uuid4()
    state = derive_bulk_state(_bulk(), [_item(BulkItemState.ACTIVE, job)], {job: JobState.AVAILABLE})
    assert state is DerivedBulkState.COMPLETED


def test_active_con_job_failed_cuenta_como_fallido() -> None:
    job = uuid.uuid4()
    state = derive_bulk_state(_bulk(), [_item(BulkItemState.ACTIVE, job)], {job: JobState.FAILED})
    assert state is DerivedBulkState.COMPLETED_WITH_ERRORS


def test_active_con_job_purgado_no_espera_nada() -> None:
    assert derive_bulk_state(_bulk(), [_item(BulkItemState.ACTIVE, None)], {}) is (
        DerivedBulkState.COMPLETED
    )
    assert derive_bulk_state(_bulk(), [_item(BulkItemState.ACTIVE, uuid.uuid4())], {}) is (
        DerivedBulkState.COMPLETED
    )


def test_lote_cancelado_sin_nada_en_curso_es_cancelled() -> None:
    state = _derive([BulkItemState.CANCELLED, BulkItemState.FAILED], bulk=_bulk(BulkState.CANCELLED))
    assert state is DerivedBulkState.CANCELLED


def test_lote_cancelado_con_algo_en_curso_sigue_en_curso() -> None:
    state = _derive([BulkItemState.DEFERRED], bulk=_bulk(BulkState.CANCELLED))
    assert state is DerivedBulkState.IN_PROGRESS


def test_needs_pick_gana_a_los_fallos() -> None:
    state = _derive([BulkItemState.NEEDS_PICK, BulkItemState.FAILED, BulkItemState.FULFILLED])
    assert state is DerivedBulkState.WAITING_FOR_CHOICES


def test_fallos_sin_picks() -> None:
    state = _derive([BulkItemState.FAILED, BulkItemState.CANCELLED, BulkItemState.FULFILLED])
    assert state is DerivedBulkState.COMPLETED_WITH_ERRORS


def test_cancelacion_individual_sin_picks_ni_fallos() -> None:
    state = _derive([BulkItemState.CANCELLED, BulkItemState.FULFILLED])
    assert state is DerivedBulkState.PARTIALLY_COMPLETED


def test_todo_cumplido_es_completed() -> None:
    assert _derive([BulkItemState.FULFILLED, BulkItemState.FULFILLED]) is DerivedBulkState.COMPLETED


def test_solo_en_curso_y_esperando_elecciones_se_anuncian_en_las_listas() -> None:
    assert ACTIVE_BULK_STATES == {
        DerivedBulkState.IN_PROGRESS,
        DerivedBulkState.WAITING_FOR_CHOICES,
    }
