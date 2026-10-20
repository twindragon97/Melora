"""`bulk_download_summary` (m14 S6): las siete claves del resumen de un lote."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime

from melora.acquisition.bulk_state import bulk_download_summary
from melora.acquisition.bulk_store import BulkItemSnapshot, BulkSnapshot
from melora.acquisition.models import BulkItemState, BulkSourceKind, BulkState, JobState

_NOW = datetime(2026, 10, 20, tzinfo=UTC)


def _bulk(item_count: int) -> BulkSnapshot:
    return BulkSnapshot(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(uuid.uuid4()),
        created_session_id=None,
        state=BulkState.ACTIVE,
        created_at=_NOW,
        finished_at=None,
        cancelled_at=None,
        item_count=item_count,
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


def test_siete_claves_y_lote_sin_items_todo_disponible() -> None:
    summary = bulk_download_summary(_bulk(4), [], {})
    assert summary == {
        "total": 4,
        "available": 4,
        "downloading": 0,
        "queued": 0,
        "needs_pick": 0,
        "failed": 0,
        "cancelled": 0,
    }


def test_cada_estado_de_item_cae_en_su_clave() -> None:
    downloading, queued, done, failed_job, purged = (uuid.uuid4() for _ in range(5))
    items = [
        _item(BulkItemState.ACTIVE, downloading),
        _item(BulkItemState.ACTIVE, queued),
        _item(BulkItemState.ACTIVE, done),
        _item(BulkItemState.ACTIVE, failed_job),
        _item(BulkItemState.ACTIVE, purged),
        _item(BulkItemState.DEFERRED),
        _item(BulkItemState.NEEDS_PICK),
        _item(BulkItemState.FAILED),
        _item(BulkItemState.FULFILLED),
        _item(BulkItemState.CANCELLED),
    ]
    job_states = {
        downloading: JobState.VALIDATING,
        queued: JobState.PAUSED,
        done: JobState.AVAILABLE,
        failed_job: JobState.FAILED,
    }
    # 3 pistas ya disponibles al hacer la foto, sin item.
    summary = bulk_download_summary(_bulk(len(items) + 3), items, job_states)
    assert summary == {
        "total": 13,
        "available": 3 + 1 + 1,  # sin item + job disponible + item fulfilled
        "downloading": 1,
        "queued": 2,  # job en cola + diferido
        "needs_pick": 1,
        "failed": 2,  # item failed + job fallido
        "cancelled": 1,
    }


def test_job_resolviendo_cuenta_en_cola_no_descargando() -> None:
    job = uuid.uuid4()
    summary = bulk_download_summary(
        _bulk(1), [_item(BulkItemState.ACTIVE, job)], {job: JobState.RESOLVING}
    )
    assert (summary["queued"], summary["downloading"]) == (1, 0)


def test_item_active_sin_job_en_el_mapa_no_cuenta_en_ninguna_clave() -> None:
    item = replace(_item(BulkItemState.ACTIVE, uuid.uuid4()))
    summary = bulk_download_summary(_bulk(1), [item], {})
    assert summary["total"] == 1
    assert sum(v for k, v in summary.items() if k != "total") == 0
