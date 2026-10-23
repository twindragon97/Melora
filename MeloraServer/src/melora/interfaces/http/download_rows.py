"""Filas de `GET /me/downloads` (M14 S8, `m14-download-all.md` §4 y §19).

Una fila por `(track_id, variant_key)` del usuario, o por `external_video_id`
para una canción externa todavía sin pista. Cada fila sale de una de cuatro
fuentes, y una misma pista puede estar en varias a la vez (un job vivo y un
item diferido de otro lote, un fallo antiguo y una solicitud nueva...). Este
módulo es la **única** función que decide cuál manda; es pura (sin base de
datos) para poder probar la precedencia sola.

Precedencia: la **misma** que la escalera de las listas, definida una sola
vez en `track_row.ROW_PRECEDENCE` (m14 §19.2): `needs_pick` > job
`downloading` > job `queued` > job `matching` > diferido `matching` > diferido
`queued` > `failed`. Un fallo sólo sobrevive si nada más vivo habla de esa
pista: pedirla otra vez lo sustituye.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import StrEnum

from melora.acquisition.bulk_store import BulkItemSnapshot
from melora.acquisition.models import JobState, is_paused_by_you
from melora.acquisition.store import FailedJob, OwnDownloadSnapshot
from melora.interfaces.http.track_row import (
    OwnBatchItemPhase,
    RowRung,
    own_batch_item_phase,
    own_job_phase,
    rung_availability,
    rung_of_batch_phase,
    rung_of_job_phase,
    rung_rank,
)
from melora.matching.store import OpenPick


class DownloadRowState(StrEnum):
    MATCHING = "matching"
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    NEEDS_PICK = "needs_pick"
    FAILED = "failed"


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


def _row_state(rung: RowRung) -> DownloadRowState:
    return DownloadRowState(rung_availability(rung).value)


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
    def is_paused_by_you(self) -> bool:
        """Interno, no se serializa: la fila se ve «Paused by you» (D-233)."""
        return self.job is not None and is_paused_by_you(
            self.job.requester_state, self.job.state
        )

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


def _row_from_live_job(snapshot: OwnDownloadSnapshot) -> tuple[RowRung, DownloadRow] | None:
    # D-233: con la solicitud propia `paused` decide la proyección, no el job real.
    paused_by_you = is_paused_by_you(snapshot.requester_state, snapshot.state)
    state = JobState.QUEUED if paused_by_you else snapshot.state
    phase = own_job_phase(state)
    if phase is None:
        return None
    rung = rung_of_job_phase(phase)
    return rung, DownloadRow(
        row_state=_row_state(rung),
        track_id=snapshot.track_id,
        variant_key=snapshot.variant_key,
        external_video_id=None,
        display_snapshot=None,
        job=snapshot,
        resolution_id=None,
        failure_reason=None if paused_by_you else snapshot.failure_reason,
        failure_class=None,
    )


def _row_from_batch_item(item: BulkItemSnapshot) -> tuple[RowRung, DownloadRow] | None:
    phase = own_batch_item_phase(
        item.state.value, None if item.deferred_reason is None else item.deferred_reason.value
    )
    if phase is None:
        return None
    rung = rung_of_batch_phase(phase)
    row_state = _row_state(rung)
    failure_class: str | None = None
    if phase is OwnBatchItemPhase.FAILED:
        failure_class = None if item.failure_class is None else item.failure_class.value
    is_external = item.track_id is None
    return rung, DownloadRow(
        row_state=row_state,
        track_id=item.track_id,
        variant_key=item.variant_key,
        external_video_id=item.external_video_id,
        display_snapshot=dict(item.display_snapshot) if is_external else None,
        job=None,
        resolution_id=item.resolution_id if row_state is DownloadRowState.NEEDS_PICK else None,
        failure_reason=None,
        failure_class=failure_class,
    )


def _row_from_open_pick(pick: OpenPick) -> tuple[RowRung, DownloadRow]:
    return RowRung.NEEDS_PICK, DownloadRow(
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


def _row_from_failed_job(failed: FailedJob) -> tuple[RowRung, DownloadRow]:
    return RowRung.FAILED, DownloadRow(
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
    candidates: list[tuple[RowRung, DownloadRow]] = []
    for snapshot in live_jobs:
        candidate = _row_from_live_job(snapshot)
        if candidate is not None:
            candidates.append(candidate)
    for item in batch_items:
        candidate = _row_from_batch_item(item)
        if candidate is not None:
            candidates.append(candidate)
    candidates.extend(_row_from_open_pick(pick) for pick in open_picks)
    candidates.extend(_row_from_failed_job(failed) for failed in failed_jobs)

    merged: dict[tuple[object, ...], tuple[RowRung, DownloadRow]] = {}
    known_video_ids: dict[tuple[object, ...], str] = {}
    for rung, row in candidates:
        key = _key(row.track_id, row.variant_key, row.external_video_id)
        if row.external_video_id is not None:
            known_video_ids.setdefault(key, row.external_video_id)
        current = merged.get(key)
        if current is None or rung_rank(rung) < rung_rank(current[0]):
            merged[key] = (rung, row)
    # La fila ganadora puede ser un job que no sabe de qué resultado externo
    # vino; el item de lote de la misma clave sí (enmienda M19 §2, S8a).
    return [
        row
        if row.external_video_id is not None or key not in known_video_ids
        else replace(row, external_video_id=known_video_ids[key])
        for key, (_, row) in merged.items()
    ]


def row_key(row: DownloadRow) -> tuple[object, ...]:
    """La clave con la que `merge_download_rows` identifica una fila; el hub de
    tiempo real compara filas por ella (M19 S8b)."""
    return _key(row.track_id, row.variant_key, row.external_video_id)
