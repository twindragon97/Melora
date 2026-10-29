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
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from melora.acquisition.bulk_store import BulkItemSnapshot
from melora.acquisition.models import JobState, RequesterState, is_paused_by_you
from melora.acquisition.store import FailedJob, InstanceWaitState, OwnDownloadSnapshot
from melora.interfaces.http.download_artwork import parse_snapshot_artwork_id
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


class QueueWait(StrEnum):
    """Por qué espera una fila en cola (ADR-0028 §6, U10). Cada valor es un
    texto del cliente; ninguno cuantifica ni identifica a otros usuarios."""

    PAUSED_BY_YOU = "paused_by_you"
    PAUSED_BY_ADMIN = "paused_by_admin"
    SLOWED_DOWN = "slowed_down"
    ONE_AT_A_TIME = "one_at_a_time"
    YOUR_LIMIT = "your_limit"
    WAITING_TURN = "waiting_turn"
    DEFERRED = "deferred"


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
    #: Clave de orden §5.2 de ADR-0028 si la fila está en la `Q` (`queued` o, desde
    #: D-243, «Matching…») y **no** es «Paused by you»; `None` en cualquier otra.
    #: Interno, no se serializa.
    queue_order: QueueOrder | None = None
    #: La fila está en la `Q` de un lote (en cola, con lote, no suelta, no
    #: «Paused by you»): tocarla rota. Se serializa como `reprioritizable`.
    is_reprioritizable: bool = False
    #: `#n` (ADR-0028 §5.3), lo pone `merge_download_rows` al ordenar.
    queue_position: int | None = None
    #: Sólo filas que se ven `queued`; `None` en el resto. Lo pone `merge_download_rows`.
    queue_wait: QueueWait | None = None
    #: Item diferido de un lote (sin job) y si su dueño está en pausa.
    is_deferred_item: bool = False
    is_owner_paused_item: bool = False
    #: Lote al que pertenece un item diferido (ADR-0028 §5.1: se rota por
    #: `bulk_id` + `track_id`); `None` en toda fila que no sea diferida.
    bulk_id: uuid.UUID | None = None
    #: Carátula guardada en el jsonb del item externo (M27 S9c, R-L5). Interno, no se
    #: serializa: la fila lleva el objeto resuelto, nunca este id.
    artwork_id: uuid.UUID | None = None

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
    track_id: uuid.UUID | None,
    variant_key: str | None,
    external_video_id: str | None,
    resolution_id: uuid.UUID | None = None,
) -> tuple[object, ...]:
    if track_id is not None:
        return ("track", track_id, variant_key)
    if external_video_id is None and resolution_id is not None:
        # Pick de importación (M20 [DM-9]): sin pista ni vid, cada expediente es su fila.
        return ("resolution", resolution_id)
    return ("external", external_video_id)


#: `(eff_local_rank, bulk ausente, -bulk.created_at, bulk_id presente, bulk_id,
#: pedida en, desempate)`: `ORDER BY` de ADR-0028 §5.2 con `NULLS LAST` /
#: `NULLS FIRST` hechos explícitos para que Python ordene igual que Postgres.
QueueOrder = tuple[int, int, int, int, int, int, int]

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)


def _microseconds(moment: datetime | None) -> int:
    if moment is None:
        return 0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return (moment - _EPOCH) // _MICROSECOND


def _queue_order(
    *,
    local_rank: int,
    bulk_created_at: datetime | None,
    bulk_id: uuid.UUID | None,
    requested_at: datetime | None,
    tiebreak: uuid.UUID,
) -> QueueOrder:
    return (
        local_rank,
        1 if bulk_created_at is None else 0,
        -_microseconds(bulk_created_at),
        0 if bulk_id is None else 1,
        0 if bulk_id is None else bulk_id.int,
        _microseconds(requested_at),
        tiebreak.int,
    )


def _row_from_live_job(snapshot: OwnDownloadSnapshot) -> tuple[RowRung, DownloadRow] | None:
    # D-233: con la solicitud propia `paused` decide la proyección, no el job real.
    paused_by_you = is_paused_by_you(snapshot.requester_state, snapshot.state)
    # `Q` (ADR-0028 §5.3): solicitud propia `active` sobre un job `queued`.
    is_in_queue = snapshot.state is JobState.QUEUED and snapshot.requester_state is RequesterState.ACTIVE
    is_reprioritizable = is_in_queue and snapshot.is_rotatable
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
        queue_order=_queue_order(
            local_rank=snapshot.eff_local_rank,
            bulk_created_at=snapshot.eff_bulk_created_at,
            bulk_id=snapshot.eff_bulk_id,
            requested_at=snapshot.queue_requested_at,
            tiebreak=snapshot.job_id,
        )
        if is_in_queue
        else None,
        is_reprioritizable=is_reprioritizable,
        # Lote que gobierna el rango de la solicitud PROPIA (D-34); sólo en filas
        # rotables, para que el cliente reproduzca la rotación con varios lotes.
        bulk_id=snapshot.eff_bulk_id if is_reprioritizable else None,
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
    # Un item diferido en cola va en la cola salvo que su dueño esté en pausa
    # («Paused by you»); `Q` no lo cuenta y rotarlo daría 409 (S6b1).
    # D-243: «Matching…» también está en `Q`, así que también lleva `queue_order`
    # (se mueve al rotar) aunque no tenga `#n`.
    is_rotatable_phase = phase in (OwnBatchItemPhase.QUEUED, OwnBatchItemPhase.MATCHING)
    is_in_queue = is_rotatable_phase and not item.owner_paused
    return rung, DownloadRow(
        row_state=row_state,
        track_id=item.track_id,
        variant_key=item.variant_key,
        external_video_id=item.external_video_id,
        # El `artwork_id` del jsonb se saca de la copia que sale al cliente (R-L5).
        display_snapshot=(
            {name: value for name, value in item.display_snapshot.items() if name != "artwork_id"}
            if is_external
            else None
        ),
        artwork_id=parse_snapshot_artwork_id(item.display_snapshot) if is_external else None,
        job=None,
        resolution_id=item.resolution_id if row_state is DownloadRowState.NEEDS_PICK else None,
        failure_reason=None,
        failure_class=failure_class,
        # Decisión propia: el item no tiene `job_requester`, así que se coloca
        # como lo haría su lote (`position`, `bulk.created_at`, `bulk.id`).
        queue_order=_queue_order(
            local_rank=item.position,
            bulk_created_at=item.bulk_created_at,
            bulk_id=item.bulk_id,
            requested_at=item.created_at,
            tiebreak=item.id,
        )
        if is_in_queue
        else None,
        # D-243: una fila «Matching…» (diferida por identidad o materialización)
        # también está en `Q`, así que también rota; su `#n` sigue siendo nulo.
        is_reprioritizable=is_in_queue,
        is_deferred_item=phase is OwnBatchItemPhase.QUEUED,
        is_owner_paused_item=item.owner_paused,
        bulk_id=item.bulk_id if is_rotatable_phase else None,
    )


def _row_from_open_pick(pick: OpenPick) -> tuple[RowRung, DownloadRow]:
    return RowRung.NEEDS_PICK, DownloadRow(
        row_state=DownloadRowState.NEEDS_PICK,
        track_id=pick.track_id,
        variant_key=pick.variant_key,
        external_video_id=None,
        display_snapshot=pick.display_snapshot,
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
    wait_state: InstanceWaitState | None = None,
    video_ids_by_track: Mapping[tuple[uuid.UUID, str | None], str] | None = None,
) -> list[DownloadRow]:
    """Una fila por `(track, variant)` o por `external_video_id`.

    `video_ids_by_track` siembra el vid de las filas con pista cuyo item de lote
    ya no se lista (`active`, `fulfilled`); un vid de una fila listada tiene
    prioridad.

    Si dos fuentes empatan en estado gana la primera de este orden: job vivo,
    item de lote, pick abierto, job fallido (la que lleva más datos del job).
    El orden de salida es el de primera aparición de cada clave. `wait_state` es
    la lectura única de la instancia para `queue_wait`; sin ella, la instancia se
    supone libre.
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
        key = row_key(row)
        if row.external_video_id is not None:
            known_video_ids.setdefault(key, row.external_video_id)
        current = merged.get(key)
        if current is None or rung_rank(rung) < rung_rank(current[0]):
            merged[key] = (rung, row)
    for (track_id, variant_key), video_id in (video_ids_by_track or {}).items():
        known_video_ids.setdefault(_key(track_id, variant_key, None), video_id)
    # La fila ganadora puede ser un job que no sabe de qué resultado externo
    # vino; el item de lote de la misma clave sí (enmienda M19 §2, S8a).
    rows = [
        row
        if row.external_video_id is not None or key not in known_video_ids
        else replace(row, external_video_id=known_video_ids[key])
        for key, (_, row) in merged.items()
    ]
    wait = InstanceWaitState() if wait_state is None else wait_state
    return _order_by_projection([replace(row, queue_wait=queue_wait_of(row, wait)) for row in rows])


def queue_wait_of(row: DownloadRow, wait_state: InstanceWaitState) -> QueueWait | None:
    """Precedencia de ADR-0028 §6, de arriba abajo. Sólo las filas que se ven
    `queued` llevan valor.

    «Paused by you» gana siempre, también a un item diferido; un diferido que
    no está en pausa dice `deferred` y no lo que haga la instancia, porque no
    espera al planificador sino a que acaben las suyas.
    """
    if row.row_state is not DownloadRowState.QUEUED:
        return None
    if row.is_paused_by_you or row.is_owner_paused_item:
        return QueueWait.PAUSED_BY_YOU
    if row.is_deferred_item:
        return QueueWait.DEFERRED
    if wait_state.is_admin_paused:
        return QueueWait.PAUSED_BY_ADMIN
    if wait_state.is_brake_active:
        return QueueWait.SLOWED_DOWN
    if wait_state.is_recovering:
        return QueueWait.ONE_AT_A_TIME
    if wait_state.is_at_own_limit:
        return QueueWait.YOUR_LIMIT
    return QueueWait.WAITING_TURN


def _order_by_projection(rows: list[DownloadRow]) -> list[DownloadRow]:
    """Ordena por lo que el usuario ve (D3-A-H.2) y pone `#n`.

    Decisión propia, la mínima: las filas que se ven en cola y no son «Paused by
    you» (`queue_order`) se reparten **los huecos que ya ocupaban** en el orden de
    §5.2 de ADR-0028; el resto, incluida toda fila «Paused by you», conserva su
    sitio, que no depende del estado real de su job. Una fila «Matching…» en `Q`
    (D-243) se recoloca igual, pero no tiene `#n` ni consume número: `#n` es el
    índice 1-based entre las filas que se ven `queued`, en ese orden.
    """
    queued_slots = [index for index, row in enumerate(rows) if row.queue_order is not None]
    queued_rows = sorted(
        (rows[index] for index in queued_slots),
        key=lambda row: row.queue_order,  # type: ignore[arg-type, return-value]
    )
    ordered = list(rows)
    next_position = 1
    for slot, row in zip(queued_slots, queued_rows, strict=True):
        if row.row_state is DownloadRowState.QUEUED:
            ordered[slot] = replace(row, queue_position=next_position)
            next_position += 1
        else:
            ordered[slot] = row
    return ordered


def row_key(row: DownloadRow) -> tuple[object, ...]:
    """La clave con la que `merge_download_rows` identifica una fila; el hub de
    tiempo real compara filas por ella (M19 S8b)."""
    return _key(row.track_id, row.variant_key, row.external_video_id, row.resolution_id)
