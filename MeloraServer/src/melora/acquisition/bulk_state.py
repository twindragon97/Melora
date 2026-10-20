"""Estado derivado de un lote de «Download all» (ADR-0005 §16.10, m14 §4).

Función pura: no lee la base de datos. Quien la llama le da los items y el estado
de los jobs de los items `active`. La usan las listas (`active_bulk`, M14 S7b) y
las rutas de lote (S6), para que haya una sola definición de «en curso».
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from enum import StrEnum

from melora.acquisition.bulk_store import BulkItemSnapshot, BulkSnapshot
from melora.acquisition.models import BulkItemState, BulkState, JobState

#: Un job en uno de estos estados ya no espera nada (`TERMINAL_STATES_SQL`).
_TERMINAL_JOB_STATES = frozenset({JobState.AVAILABLE, JobState.FAILED, JobState.CANCELLED})


class DerivedBulkState(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    COMPLETED_WITH_ERRORS = "completed_with_errors"
    WAITING_FOR_CHOICES = "waiting_for_choices"
    PARTIALLY_COMPLETED = "partially_completed"
    CANCELLED = "cancelled"


#: Los estados que una lista anuncia como `active_bulk`: aún hay algo que hacer
#: o algo que elegir (m14 §19.4).
ACTIVE_BULK_STATES = frozenset({DerivedBulkState.IN_PROGRESS, DerivedBulkState.WAITING_FOR_CHOICES})


def effective_item_state(
    item: BulkItemSnapshot, job_states: Mapping[uuid.UUID, JobState]
) -> BulkItemState | None:
    """El estado del item tal como se lee ahora.

    `fulfilled`/`failed` se derivan del job al leer y el drenador los asienta
    después (enmienda M14 de §16.10). Un item `active` con job terminal es
    `fulfilled` si el job quedó `available` y `failed` en otro caso. Devuelve
    `None` para un item `active` cuyo job ya no existe (purgado): no espera nada
    y tampoco consta como cumplido ni fallido.
    """
    if item.state is not BulkItemState.ACTIVE:
        return item.state
    job_state = None if item.job_id is None else job_states.get(item.job_id)
    if job_state is None:
        return None
    if job_state not in _TERMINAL_JOB_STATES:
        return BulkItemState.ACTIVE
    return BulkItemState.FULFILLED if job_state is JobState.AVAILABLE else BulkItemState.FAILED


def derive_bulk_state(
    bulk: BulkSnapshot,
    items: Sequence[BulkItemSnapshot],
    job_states: Mapping[uuid.UUID, JobState],
) -> DerivedBulkState:
    """La tabla de precedencia de ADR-0005 §16.10, en orden.

    `job_states` mapea `job_id` al estado del job para los items `active`; un
    job ausente del mapa se trata como purgado (mismo criterio que
    `bulk_store._LIVE_BULK_ITEM_SQL`). `needs_pick` mantiene vivo el lote
    (`waiting_for_choices`); no depende del estado guardado salvo `cancelled`.
    """
    states = [effective_item_state(item, job_states) for item in items]
    if any(state in (BulkItemState.DEFERRED, BulkItemState.ACTIVE) for state in states):
        return DerivedBulkState.IN_PROGRESS
    if bulk.state is BulkState.CANCELLED:
        return DerivedBulkState.CANCELLED
    if BulkItemState.NEEDS_PICK in states:
        return DerivedBulkState.WAITING_FOR_CHOICES
    if BulkItemState.FAILED in states:
        return DerivedBulkState.COMPLETED_WITH_ERRORS
    if BulkItemState.CANCELLED in states:
        return DerivedBulkState.PARTIALLY_COMPLETED
    return DerivedBulkState.COMPLETED


#: Estados de job que cuentan como «descargando» en el resumen; el resto de los
#: no terminales (en cola, pausado, identificando) cuenta como «en cola», igual
#: que la fila de una lista (`track_row._JOB_PHASE`).
_DOWNLOADING_JOB_STATES = frozenset({JobState.DOWNLOADING, JobState.VALIDATING})


def bulk_download_summary(
    bulk: BulkSnapshot,
    items: Sequence[BulkItemSnapshot],
    job_states: Mapping[uuid.UUID, JobState],
) -> dict[str, int]:
    """`download_summary` de un lote, con las siete claves de `TrackListDownloadSummary`.

    `total` es `item_count`; las pistas que ya estaban disponibles al hacer la
    foto no tienen item y entran en `available` (`item_count - len(items)`). Un
    item `deferred` cuenta en `queued`. Un item `active` cuyo job se purgó no
    consta en ninguna clave salvo `total` (mismo criterio que `effective_item_state`).
    """
    summary = {
        "total": bulk.item_count,
        "available": bulk.item_count - len(items),
        "downloading": 0,
        "queued": 0,
        "needs_pick": 0,
        "failed": 0,
        "cancelled": 0,
    }
    for item in items:
        state = effective_item_state(item, job_states)
        if state is BulkItemState.FULFILLED:
            summary["available"] += 1
        elif state is BulkItemState.DEFERRED:
            summary["queued"] += 1
        elif state is BulkItemState.ACTIVE:
            job_state = job_states[item.job_id] if item.job_id is not None else None
            downloading = job_state in _DOWNLOADING_JOB_STATES
            summary["downloading" if downloading else "queued"] += 1
        elif state is not None:
            summary[state.value] += 1
    return summary
