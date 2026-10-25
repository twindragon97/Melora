"""Una fila «Matching…» rotada se mueve en la proyección de `GET /me/downloads` (M15 X6a, D-243).

Puro, sin base. La fila «Matching…» en `Q` lleva `queue_order` (se recoloca con las
colas) pero no `#n`, y no consume número de las demás.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from melora.acquisition.bulk_store import BulkItemSnapshot
from melora.acquisition.models import BulkDeferredReason, BulkItemState
from melora.interfaces.http.download_rows import DownloadRow, merge_download_rows
from melora.interfaces.http.track_row import RowAvailability

_T0 = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)


def _deferred(
    *,
    position: int,
    owner_paused: bool = False,
    reason: BulkDeferredReason = BulkDeferredReason.QUOTA,
) -> BulkItemSnapshot:
    return BulkItemSnapshot(
        id=uuid.uuid4(), bulk_id=uuid.UUID(int=1), position=position, track_id=uuid.uuid4(),
        variant_key="studio", external_video_id=None, display_snapshot={}, job_id=None,
        resolution_id=None, state=BulkItemState.DEFERRED, deferred_reason=reason,
        failure_class=None, attempts=0, next_attempt_at=None, created_at=_T0,
        resolved_at=None, bulk_created_at=_T0, owner_paused=owner_paused,
    )


def _merge(items) -> list[DownloadRow]:
    return merge_download_rows(
        live_jobs=[], batch_items=list(items), open_picks=[], failed_jobs=[]
    )


def _track_ids(rows: list[DownloadRow]) -> list[uuid.UUID | None]:
    return [row.track_id for row in rows]


def test_matching_rotada_sale_la_primera_de_su_lote_y_sin_numero() -> None:
    first_queued = _deferred(position=0)
    second_queued = _deferred(position=1)
    rotated_matching = _deferred(position=-1, reason=BulkDeferredReason.IDENTITY)

    rows = _merge([first_queued, second_queued, rotated_matching])

    assert _track_ids(rows) == [
        rotated_matching.track_id, first_queued.track_id, second_queued.track_id,
    ]
    assert rows[0].row_state.value == RowAvailability.MATCHING.value
    assert rows[0].queue_order is not None
    assert rows[0].queue_position is None


def test_las_colas_conservan_numeros_1_a_n_sin_huecos_con_matching_intercalada() -> None:
    queued_a = _deferred(position=0)
    matching_middle = _deferred(position=1, reason=BulkDeferredReason.MATERIALIZATION)
    queued_b = _deferred(position=2)
    queued_c = _deferred(position=3)

    rows = _merge([queued_c, matching_middle, queued_a, queued_b])

    by_track = {row.track_id: row for row in rows}
    assert by_track[queued_a.track_id].queue_position == 1
    assert by_track[queued_b.track_id].queue_position == 2
    assert by_track[queued_c.track_id].queue_position == 3
    assert by_track[matching_middle.track_id].queue_position is None


def test_matching_pausada_por_su_dueno_no_tiene_orden_y_conserva_su_sitio() -> None:
    queued_late = _deferred(position=5)
    paused_matching = _deferred(
        position=-1, owner_paused=True, reason=BulkDeferredReason.IDENTITY
    )
    queued_early = _deferred(position=0)

    rows = _merge([queued_late, paused_matching, queued_early])

    assert _track_ids(rows) == [
        queued_early.track_id, paused_matching.track_id, queued_late.track_id,
    ]
    assert rows[1].queue_order is None
    assert rows[1].queue_position is None
    assert [rows[0].queue_position, rows[2].queue_position] == [1, 2]
