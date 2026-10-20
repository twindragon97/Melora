"""Filas de `GET /me/downloads` (M14 S8, `m14-download-all.md` §4 y §19).

Una fila por `(track_id, variant_key)` del usuario, o por `external_video_id`
para una canción externa todavía sin pista. Cada fila sale de una de cuatro
fuentes, y una misma pista puede estar en varias a la vez (un job vivo y un
item diferido de otro lote, un fallo antiguo y una solicitud nueva...). Este
módulo es la **única** función que decide cuál manda; es pura (sin base de
datos) para poder probar la precedencia sola.

Precedencia, de más a menos informativa para quien mira la pantalla:
`downloading` > `queued` > `matching` > `needs_pick` > `failed`. Un fallo sólo
sobrevive si nada más vivo habla de esa pista: pedirla otra vez lo sustituye.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from melora.acquisition.bulk_store import BulkItemSnapshot
from melora.acquisition.models import (
    BulkDeferredReason,
    BulkItemState,
    JobState,
)
from melora.acquisition.store import FailedJob, OwnDownloadSnapshot
from melora.interfaces.http.track_row import OwnJobPhase, own_job_phase
from melora.matching.store import OpenPick


class DownloadRowState(StrEnum):
    MATCHING = "matching"
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    NEEDS_PICK = "needs_pick"
    FAILED = "failed"


#: Menor número = gana. Ver el docstring del módulo.
_PRECEDENCE: dict[DownloadRowState, int] = {
    DownloadRowState.DOWNLOADING: 0,
    DownloadRowState.QUEUED: 1,
    DownloadRowState.MATCHING: 2,
    DownloadRowState.NEEDS_PICK: 3,
    DownloadRowState.FAILED: 4,
}

#: El `state` heredado de las filas con job es el `JobState` crudo. Las filas
#: sin job lo rellenan con el `JobState` más parecido para que un cliente que
#: sólo lee `state` no reciba `null` donde espera una cadena.
_LEGACY_STATE_WITHOUT_JOB: dict[DownloadRowState, JobState] = {
    DownloadRowState.MATCHING: JobState.REQUESTED,
    DownloadRowState.QUEUED: JobState.QUEUED,
    DownloadRowState.DOWNLOADING: JobState.DOWNLOADING,
    DownloadRowState.NEEDS_PICK: JobState.AWAITING_PICK,
    DownloadRowState.FAILED: JobState.FAILED,
}

_ROW_STATE_BY_PHASE: dict[OwnJobPhase, DownloadRowState] = {
    OwnJobPhase.MATCHING: DownloadRowState.MATCHING,
    OwnJobPhase.QUEUED: DownloadRowState.QUEUED,
    OwnJobPhase.DOWNLOADING: DownloadRowState.DOWNLOADING,
}

_ROW_STATE_BY_DEFERRED_REASON: dict[BulkDeferredReason, DownloadRowState] = {
    BulkDeferredReason.QUOTA: DownloadRowState.QUEUED,
    BulkDeferredReason.DAILY_CAP: DownloadRowState.QUEUED,
    BulkDeferredReason.IDENTITY: DownloadRowState.MATCHING,
    BulkDeferredReason.MATERIALIZATION: DownloadRowState.MATCHING,
}


@dataclass(frozen=True, slots=True)
class DownloadRow:
    """Una fila ya fusionada. `job` sólo existe si hay un job detrás."""

    row_state: DownloadRowState
    track_id: uuid.UUID | None
    variant_key: str | None
    external_video_id: str | None
    display_snapshot: dict[str, object] | None
    job: OwnDownloadSnapshot | None
    resolution_id: uuid.UUID | None
    failure_reason: str | None
    failure_class: str | None

    @property
    def legacy_state(self) -> str:
        if self.job is not None:
            return self.job.state.value
        return _LEGACY_STATE_WITHOUT_JOB[self.row_state].value


def _key(
    track_id: uuid.UUID | None, variant_key: str | None, external_video_id: str | None
) -> tuple[object, ...]:
    if track_id is not None:
        return ("track", track_id, variant_key)
    return ("external", external_video_id)


def _row_from_live_job(snapshot: OwnDownloadSnapshot) -> DownloadRow | None:
    phase = own_job_phase(snapshot.state)
    if phase is None:
        # `awaiting_pick` es pick de fuente: lo más cercano es `needs_pick`.
        if snapshot.state is not JobState.AWAITING_PICK:
            return None
        row_state = DownloadRowState.NEEDS_PICK
    else:
        row_state = _ROW_STATE_BY_PHASE[phase]
    return DownloadRow(
        row_state=row_state,
        track_id=snapshot.track_id,
        variant_key=snapshot.variant_key,
        external_video_id=None,
        display_snapshot=None,
        job=snapshot,
        resolution_id=None,
        failure_reason=snapshot.failure_reason,
        failure_class=None,
    )


def _row_from_batch_item(item: BulkItemSnapshot) -> DownloadRow | None:
    failure_class: str | None = None
    if item.state is BulkItemState.DEFERRED and item.deferred_reason is not None:
        row_state = _ROW_STATE_BY_DEFERRED_REASON[item.deferred_reason]
    elif item.state is BulkItemState.NEEDS_PICK:
        row_state = DownloadRowState.NEEDS_PICK
    elif item.state is BulkItemState.FAILED:
        row_state = DownloadRowState.FAILED
        failure_class = None if item.failure_class is None else item.failure_class.value
    else:
        return None
    is_external = item.track_id is None
    return DownloadRow(
        row_state=row_state,
        track_id=item.track_id,
        variant_key=item.variant_key,
        external_video_id=item.external_video_id if is_external else None,
        display_snapshot=dict(item.display_snapshot) if is_external else None,
        job=None,
        resolution_id=item.resolution_id if row_state is DownloadRowState.NEEDS_PICK else None,
        failure_reason=None,
        failure_class=failure_class,
    )


def _row_from_open_pick(pick: OpenPick) -> DownloadRow:
    return DownloadRow(
        row_state=DownloadRowState.NEEDS_PICK,
        track_id=pick.track_id,
        variant_key=pick.variant_key,
        external_video_id=None,
        display_snapshot=None,
        job=None,
        resolution_id=pick.resolution_id,
        failure_reason=None,
        failure_class=None,
    )


def _row_from_failed_job(failed: FailedJob) -> DownloadRow:
    return DownloadRow(
        row_state=DownloadRowState.FAILED,
        track_id=failed.snapshot.track_id,
        variant_key=failed.snapshot.variant_key,
        external_video_id=None,
        display_snapshot=None,
        job=failed.snapshot,
        resolution_id=None,
        failure_reason=failed.snapshot.failure_reason,
        failure_class=failed.failure_class,
    )


def merge_download_rows(
    *,
    live_jobs: Iterable[OwnDownloadSnapshot],
    batch_items: Iterable[BulkItemSnapshot],
    open_picks: Iterable[OpenPick],
    failed_jobs: Iterable[FailedJob],
) -> list[DownloadRow]:
    """Una fila por `(track, variant)` o por `external_video_id`.

    Si dos fuentes empatan en estado gana la primera de este orden: job vivo,
    item de lote, pick abierto, job fallido (la que lleva más datos del job).
    El orden de salida es el de primera aparición de cada clave.
    """
    candidates: list[DownloadRow] = []
    for snapshot in live_jobs:
        row = _row_from_live_job(snapshot)
        if row is not None:
            candidates.append(row)
    for item in batch_items:
        row = _row_from_batch_item(item)
        if row is not None:
            candidates.append(row)
    candidates.extend(_row_from_open_pick(pick) for pick in open_picks)
    candidates.extend(_row_from_failed_job(failed) for failed in failed_jobs)

    merged: dict[tuple[object, ...], DownloadRow] = {}
    for row in candidates:
        key = _key(row.track_id, row.variant_key, row.external_video_id)
        current = merged.get(key)
        if current is None or _PRECEDENCE[row.row_state] < _PRECEDENCE[current.row_state]:
            merged[key] = row
    return list(merged.values())
