"""`#n`, `reprioritizable` y el orden por proyección de `GET /me/downloads` (M15 S8a).

Puro, sin base: ADR-0028 §5.2 (orden) y §5.3 (`#n`), spec m15 §1.8 (D3-A-H.2).
El SQL que llena `eff_*` es de la integración.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from melora.acquisition.bulk_store import BulkItemSnapshot
from melora.acquisition.models import (
    BulkDeferredReason,
    BulkItemState,
    JobState,
    RequesterState,
)
from melora.acquisition.store import OwnDownloadSnapshot
from melora.interfaces.http.download_rows import DownloadRow, merge_download_rows
from melora.interfaces.http.routes.downloads import _download_list_row_body
from melora.interfaces.http.track_row import (
    OwnBatchItemPhase,
    RowAvailability,
    can_reprioritize_own,
)

_T0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
_BULK_NEW = uuid.UUID(int=2)
_BULK_OLD = uuid.UUID(int=1)


def _job(
    *,
    state: JobState = JobState.QUEUED,
    requester_state: RequesterState = RequesterState.ACTIVE,
    local_rank: int = -1,
    bulk_id: uuid.UUID | None = None,
    bulk_created_at: datetime | None = None,
    requested_at: datetime = _T0,
    is_rotatable: bool = False,
) -> OwnDownloadSnapshot:
    return OwnDownloadSnapshot(
        job_id=uuid.uuid4(), track_id=uuid.uuid4(), variant_key="studio", state=state,
        phase=None, bytes_done=0, bytes_total=None, failure_reason=None,
        requester_state=requester_state, eff_local_rank=local_rank,
        eff_bulk_created_at=bulk_created_at, eff_bulk_id=bulk_id,
        queue_requested_at=requested_at, is_rotatable=is_rotatable,
    )


def _deferred(
    *,
    position: int = 0,
    owner_paused: bool = False,
    bulk_id: uuid.UUID = _BULK_OLD,
    bulk_created_at: datetime = _T0,
    reason: BulkDeferredReason = BulkDeferredReason.QUOTA,
) -> BulkItemSnapshot:
    return BulkItemSnapshot(
        id=uuid.uuid4(), bulk_id=bulk_id, position=position, track_id=uuid.uuid4(),
        variant_key="studio", external_video_id=None, display_snapshot={}, job_id=None,
        resolution_id=None, state=BulkItemState.DEFERRED, deferred_reason=reason,
        failure_class=None, attempts=0, next_attempt_at=None, created_at=_T0,
        resolved_at=None, bulk_created_at=bulk_created_at, owner_paused=owner_paused,
    )


def _merge(*, jobs=(), items=()) -> list[DownloadRow]:
    return merge_download_rows(
        live_jobs=list(jobs), batch_items=list(items), open_picks=[], failed_jobs=[]
    )


def _by_job(rows: list[DownloadRow]) -> dict[uuid.UUID, DownloadRow]:
    return {row.job.job_id: row for row in rows if row.job is not None}


# --- 1. `#n` -----------------------------------------------------------------


def test_queue_position_es_el_indice_1_en_el_orden_de_adr_0028_5_2() -> None:
    # Pedidas en este orden (requested_at creciente), salen en el de §5.2.
    in_old_bulk_second = _job(
        local_rank=1, bulk_id=_BULK_OLD, bulk_created_at=_T0, requested_at=_T0
    )
    in_new_bulk = _job(
        local_rank=1, bulk_id=_BULK_NEW, bulk_created_at=_T0 + timedelta(hours=1),
        requested_at=_T0 + timedelta(seconds=1),
    )
    in_old_bulk_first = _job(
        local_rank=0, bulk_id=_BULK_OLD, bulk_created_at=_T0,
        requested_at=_T0 + timedelta(seconds=2),
    )
    loose_late = _job(requested_at=_T0 + timedelta(seconds=3))
    loose_early = _job(requested_at=_T0 + timedelta(seconds=2))
    jobs = [in_old_bulk_second, in_new_bulk, in_old_bulk_first, loose_late, loose_early]

    rows = _by_job(_merge(jobs=jobs))

    expected = [loose_early, loose_late, in_old_bulk_first, in_new_bulk, in_old_bulk_second]
    assert [rows[job.job_id].queue_position for job in expected] == [1, 2, 3, 4, 5]


def test_un_diferido_se_mezcla_con_los_jobs_por_position_y_lote() -> None:
    loose = _job()
    deferred = _deferred(position=0)
    job_in_bulk = _job(local_rank=1, bulk_id=_BULK_OLD, bulk_created_at=_T0)

    rows = _merge(jobs=[job_in_bulk, loose], items=[deferred])

    positions = {
        ("job" if row.job else "item"): row.queue_position
        for row in rows
        if row.job is None or row.job.job_id != loose.job_id
    }
    assert _by_job(rows)[loose.job_id].queue_position == 1
    assert positions == {"item": 2, "job": 3}


def test_solicitud_pausada_no_tiene_numero_con_el_job_en_cola_ni_descargando() -> None:
    queued_for_everyone = _job(state=JobState.QUEUED, requester_state=RequesterState.PAUSED)
    downloading_for_someone_else = _job(
        state=JobState.DOWNLOADING, requester_state=RequesterState.PAUSED
    )
    plain = _job()

    rows = _by_job(_merge(jobs=[queued_for_everyone, downloading_for_someone_else, plain]))

    assert rows[queued_for_everyone.job_id].queue_position is None
    assert rows[downloading_for_someone_else.job_id].queue_position is None
    assert rows[plain.job_id].queue_position == 1


def test_diferido_de_un_usuario_en_pausa_no_tiene_numero_y_no_cuenta() -> None:
    paused_item = _deferred(owner_paused=True)
    plain = _job()

    rows = _merge(jobs=[plain], items=[paused_item])

    assert [row.queue_position for row in rows if row.job is None] == [None]
    assert _by_job(rows)[plain.job_id].queue_position == 1


def test_filas_que_no_estan_en_cola_no_llevan_numero() -> None:
    downloading = _job(state=JobState.DOWNLOADING)
    matching = _deferred(reason=BulkDeferredReason.IDENTITY)

    rows = _merge(jobs=[downloading], items=[matching])

    assert [row.queue_position for row in rows] == [None, None]


# --- 2. `reprioritizable` ----------------------------------------------------


def test_reprioritizable_solo_en_cola_de_lote_no_suelta_y_no_pausada() -> None:
    rotatable = _job(local_rank=0, bulk_id=_BULK_OLD, bulk_created_at=_T0, is_rotatable=True)
    loose = _job(is_rotatable=False)
    paused_in_batch = _job(
        requester_state=RequesterState.PAUSED, bulk_id=_BULK_OLD, is_rotatable=False
    )
    downloading = _job(state=JobState.DOWNLOADING, is_rotatable=True)

    rows = _by_job(_merge(jobs=[rotatable, loose, paused_in_batch, downloading]))

    assert rows[rotatable.job_id].is_reprioritizable is True
    assert rows[loose.job_id].is_reprioritizable is False
    assert rows[paused_in_batch.job_id].is_reprioritizable is False
    assert rows[downloading.job_id].is_reprioritizable is False


def test_diferido_es_reprioritizable_salvo_con_su_dueno_en_pausa_tambien_matching_d243() -> None:
    free = _deferred()
    paused = _deferred(owner_paused=True)
    matching = _deferred(reason=BulkDeferredReason.IDENTITY)

    flags = {
        id(item): _merge(items=[item])[0].is_reprioritizable for item in (free, paused, matching)
    }

    assert flags == {id(free): True, id(paused): False, id(matching): True}


def test_el_cuerpo_lleva_las_dos_claves_aditivas() -> None:
    (row,) = _merge(jobs=[_job(local_rank=0, bulk_id=_BULK_OLD, is_rotatable=True)])

    body = _download_list_row_body(row, {})

    assert body["queue_position"] == 1
    assert body["reprioritizable"] is True


def test_la_fila_de_lista_no_anuncia_rotar_a_un_diferido_del_usuario_en_pausa() -> None:
    kwargs = dict(
        own_active_job_phase=None,
        own_job_is_rotatable=False,
        own_batch_item_phase=OwnBatchItemPhase.QUEUED,
    )

    assert can_reprioritize_own(RowAvailability.QUEUED, **kwargs) is True
    assert can_reprioritize_own(RowAvailability.QUEUED, **kwargs, user_is_paused=True) is False


# --- 3. orden por proyección -------------------------------------------------


def test_las_filas_en_cola_salen_en_orden_5_2_y_las_demas_conservan_su_sitio() -> None:
    late_loose = _job(requested_at=_T0 + timedelta(seconds=5))
    paused = _job(requester_state=RequesterState.PAUSED, requested_at=_T0 + timedelta(seconds=6))
    downloading = _job(state=JobState.DOWNLOADING, requested_at=_T0 + timedelta(seconds=7))
    early_loose = _job(requested_at=_T0)

    rows = _merge(jobs=[late_loose, paused, downloading, early_loose])

    assert [row.job.job_id for row in rows] == [
        early_loose.job_id, paused.job_id, downloading.job_id, late_loose.job_id,
    ]
    assert [row.queue_position for row in rows] == [1, None, None, 2]


def test_una_fila_pausada_ocupa_el_mismo_sitio_sea_cual_sea_el_estado_real_del_job() -> None:
    def order_with(state: JobState) -> list[int | None]:
        paused = _job(state=state, requester_state=RequesterState.PAUSED, requested_at=_T0)
        late = _job(requested_at=_T0 + timedelta(seconds=2))
        early = _job(requested_at=_T0 + timedelta(seconds=1))
        rows = _merge(jobs=[paused, late, early])
        assert rows[0].job.job_id == paused.job_id
        return [row.queue_position for row in rows]

    assert order_with(JobState.QUEUED) == order_with(JobState.DOWNLOADING) == [None, 1, 2]



# --- 3. `bulk_id` (M15 F9, ADR-0028 §5.1) ------------------------------------


def test_un_diferido_lleva_su_bulk_id_en_el_cuerpo() -> None:
    (row,) = _merge(items=[_deferred(bulk_id=_BULK_NEW)])

    assert row.bulk_id == _BULK_NEW
    assert _download_list_row_body(row, {})["bulk_id"] == str(_BULK_NEW)


def test_una_fila_con_job_rotable_lleva_el_bulk_id_de_su_lote() -> None:
    (row,) = _merge(jobs=[_job(local_rank=0, bulk_id=_BULK_OLD, is_rotatable=True)])

    body = _download_list_row_body(row, {})

    assert row.bulk_id == _BULK_OLD
    assert body["bulk_id"] == str(_BULK_OLD)
