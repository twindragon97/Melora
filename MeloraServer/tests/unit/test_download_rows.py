"""`interfaces/http/download_rows.py` y el cuerpo de `GET /me/downloads` (M14 S8).

Puro, sin base: la precedencia, cada fuente por separado, la fila externa con
`display_snapshot` y sin `track`, y que las once claves heredadas siguen igual.
El SQL contra datos reales es de S8-IT.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime

from melora.acquisition.bulk_store import BulkItemSnapshot
from melora.acquisition.models import (
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    JobPhase,
    JobState,
)
from melora.acquisition.store import FailedJob, OwnDownloadSnapshot
from melora.interfaces.http.download_rows import (
    DownloadRowState,
    merge_download_rows,
)
from melora.interfaces.http.routes.downloads import _download_list_row_body
from melora.matching.store import OpenPick

_TRACK = uuid.uuid4()
_OTHER_TRACK = uuid.uuid4()
_RESOLUTION = uuid.uuid4()
_DATE = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)

#: Las once claves que el cliente instalado ya parsea. No se quita ninguna.
_LEGACY_KEYS = {
    "job_id", "track_id", "variant_key", "state", "phase", "bytes_done",
    "bytes_total", "percent", "speed_bps", "eta_s", "failure_reason",
}


def _job(
    state: JobState = JobState.QUEUED,
    *,
    track_id: uuid.UUID = _TRACK,
    phase: JobPhase | None = None,
    bytes_done: int = 0,
    bytes_total: int | None = None,
) -> OwnDownloadSnapshot:
    return OwnDownloadSnapshot(
        job_id=uuid.uuid4(), track_id=track_id, variant_key="studio", state=state,
        phase=phase, bytes_done=bytes_done, bytes_total=bytes_total, failure_reason=None,
    )


def _item(
    state: BulkItemState,
    *,
    track_id: uuid.UUID | None = _TRACK,
    deferred_reason: BulkDeferredReason | None = None,
    failure_class: BulkFailureClass | None = None,
    external_video_id: str | None = None,
    snapshot: dict[str, object] | None = None,
    resolution_id: uuid.UUID | None = None,
) -> BulkItemSnapshot:
    return BulkItemSnapshot(
        id=uuid.uuid4(), bulk_id=uuid.uuid4(), position=0, track_id=track_id,
        variant_key="studio" if track_id else None, external_video_id=external_video_id,
        display_snapshot=snapshot or {}, job_id=None, resolution_id=resolution_id,
        state=state, deferred_reason=deferred_reason, failure_class=failure_class,
        attempts=0, next_attempt_at=None, created_at=_DATE, resolved_at=None,
    )


def _merge(**sources):
    return merge_download_rows(
        **{"live_jobs": [], "batch_items": [], "open_picks": [], "failed_jobs": [], **sources}
    )


# --- cada fuente sola -------------------------------------------------------


def test_job_vivo_proyecta_la_fase_con_el_mapeo_existente() -> None:
    rows = _merge(
        live_jobs=[
            _job(JobState.RESOLVING, track_id=uuid.uuid4()),
            _job(JobState.PAUSED, track_id=uuid.uuid4()),
            _job(JobState.VALIDATING, track_id=uuid.uuid4()),
        ]
    )
    assert [row.row_state for row in rows] == [
        DownloadRowState.MATCHING, DownloadRowState.QUEUED, DownloadRowState.DOWNLOADING,
    ]


def test_items_diferidos_y_needs_pick_y_failed() -> None:
    cases = [
        (_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA), "queued"),
        (_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.DAILY_CAP), "queued"),
        (_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.IDENTITY), "matching"),
        (
            _item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.MATERIALIZATION),
            "matching",
        ),
        (_item(BulkItemState.NEEDS_PICK, resolution_id=_RESOLUTION), "needs_pick"),
        (_item(BulkItemState.FAILED, failure_class=BulkFailureClass.NO_MATCH), "failed"),
    ]
    for item, expected in cases:
        (row,) = _merge(batch_items=[item])
        assert row.row_state.value == expected


def test_item_activo_o_cumplido_no_produce_fila() -> None:
    assert _merge(batch_items=[_item(BulkItemState.ACTIVE), _item(BulkItemState.FULFILLED)]) == []


def test_pick_abierto_lleva_resolution_id() -> None:
    (row,) = _merge(open_picks=[OpenPick(_TRACK, "studio", _RESOLUTION)])
    assert row.row_state is DownloadRowState.NEEDS_PICK
    assert row.resolution_id == _RESOLUTION
    assert row.job is None


def test_item_needs_pick_lleva_resolution_id() -> None:
    (row,) = _merge(batch_items=[_item(BulkItemState.NEEDS_PICK, resolution_id=_RESOLUTION)])
    assert row.resolution_id == _RESOLUTION


def test_fallo_de_job_separa_failure_reason_y_failure_class() -> None:
    failed = FailedJob(replace(_job(JobState.FAILED), failure_reason="boom"), "poison")
    (row,) = _merge(failed_jobs=[failed])
    assert row.row_state is DownloadRowState.FAILED
    body = _download_list_row_body(row, {})
    assert body["failure_reason"] == "boom"
    assert body["failure_class"] == "poison"


def test_fallo_de_item_lleva_failure_class() -> None:
    (row,) = _merge(
        batch_items=[_item(BulkItemState.FAILED, failure_class=BulkFailureClass.PROVIDER_EXHAUSTED)]
    )
    body = _download_list_row_body(row, {})
    assert body["failure_class"] == "provider_exhausted"
    assert body["failure_reason"] is None


# --- precedencia y deduplicado ---------------------------------------------


def test_precedencia_downloading_queued_matching_pick_failed() -> None:
    sources = {
        DownloadRowState.DOWNLOADING: dict(live_jobs=[_job(JobState.DOWNLOADING)]),
        DownloadRowState.QUEUED: dict(
            batch_items=[_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.QUOTA)]
        ),
        DownloadRowState.MATCHING: dict(
            batch_items=[_item(BulkItemState.DEFERRED, deferred_reason=BulkDeferredReason.IDENTITY)]
        ),
        DownloadRowState.NEEDS_PICK: dict(open_picks=[OpenPick(_TRACK, "studio", _RESOLUTION)]),
        DownloadRowState.FAILED: dict(failed_jobs=[FailedJob(_job(JobState.FAILED), "poison")]),
    }
    order = list(sources)
    for position, winner in enumerate(order):
        combined: dict[str, list] = {}
        for state in order[position:]:
            for name, values in sources[state].items():
                combined.setdefault(name, []).extend(values)
        (row,) = _merge(**combined)
        assert row.row_state is winner


def test_una_pista_distinta_o_variante_distinta_no_se_funde() -> None:
    rows = _merge(live_jobs=[_job(track_id=_TRACK), _job(track_id=_OTHER_TRACK)])
    assert len(rows) == 2


def test_externas_se_deduplican_por_external_video_id() -> None:
    first = _item(
        BulkItemState.FAILED, track_id=None, external_video_id="vid",
        failure_class=BulkFailureClass.NO_MATCH,
    )
    second = _item(
        BulkItemState.DEFERRED, track_id=None, external_video_id="vid",
        deferred_reason=BulkDeferredReason.MATERIALIZATION,
    )
    (row,) = _merge(batch_items=[first, second])
    assert row.row_state is DownloadRowState.MATCHING


# --- cuerpo -----------------------------------------------------------------


def test_fila_externa_lleva_display_snapshot_y_nunca_track() -> None:
    snapshot = {"title": "Song", "artists": ["A"], "duration_ms": 1000, "thumbnail": None}
    (row,) = _merge(
        batch_items=[
            _item(
                BulkItemState.DEFERRED, track_id=None, external_video_id="vid", snapshot=snapshot,
                deferred_reason=BulkDeferredReason.MATERIALIZATION,
            )
        ]
    )
    body = _download_list_row_body(row, {})
    assert "track" not in body
    assert body["display_snapshot"] == snapshot
    assert body["external_video_id"] == "vid"
    assert body["track_id"] is None
    assert body["row_state"] == "matching"
    assert _LEGACY_KEYS <= body.keys()


def test_fila_interna_sin_metadatos_lleva_display_snapshot_null() -> None:
    (row,) = _merge(
        batch_items=[
            _item(
                BulkItemState.DEFERRED, snapshot={"title": "x"},
                deferred_reason=BulkDeferredReason.QUOTA,
            )
        ]
    )
    body = _download_list_row_body(row, {})
    assert "track" not in body
    assert body["display_snapshot"] is None
    assert body["track_id"] == str(_TRACK)


def test_fila_con_job_conserva_exactamente_las_claves_y_valores_heredados() -> None:
    snapshot = _job(JobState.DOWNLOADING, phase=JobPhase.FETCHING, bytes_done=50, bytes_total=200)
    (row,) = _merge(live_jobs=[snapshot])
    body = _download_list_row_body(row, {})
    legacy = {key: body[key] for key in _LEGACY_KEYS}
    assert legacy == {
        "job_id": str(snapshot.job_id),
        "track_id": str(_TRACK),
        "variant_key": "studio",
        "state": "downloading",
        "phase": "fetching",
        "bytes_done": 50,
        "bytes_total": 200,
        "percent": 25.0,
        "speed_bps": None,
        "eta_s": None,
        "failure_reason": None,
    }
    assert set(body) - _LEGACY_KEYS == {
        "row_state", "resolution_id", "external_video_id", "display_snapshot", "failure_class",
    }


def test_state_heredado_de_filas_sin_job_es_una_cadena_de_jobstate() -> None:
    cases = [
        (dict(open_picks=[OpenPick(_TRACK, "studio", _RESOLUTION)]), "awaiting_pick"),
        (
            dict(batch_items=[_item(BulkItemState.FAILED, failure_class=BulkFailureClass.NO_MATCH)]),
            "failed",
        ),
    ]
    for sources, expected in cases:
        (row,) = _merge(**sources)
        assert _download_list_row_body(row, {})["state"] == expected
