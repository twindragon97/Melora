"""Proyección del progreso de un job: el aviso en memoria sobre lo persistido (M19 S7a).

Una sola definición de las reglas SA-1 para `GET /me/downloads?view=rows` y para
las filas de las listas (playlist, Liked, álbum, búsqueda, historial...): el aviso
en memoria sólo manda si el job está `downloading` en la base y `notice.attempt_no`
es el intento actual **de la base**. `NOTIFY` no está autenticado, así que además
`bytes_done` se recorta a `bytes_total` y nunca baja de lo persistido.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition import store
from melora.acquisition.models import JobPhase, JobState, OwnJobProgress
from melora.realtime.listener import ProgressNotice
from melora.realtime.progress_cache import ProgressCache


def percent_of(bytes_done: int, bytes_total: int | None) -> float | None:
    """ADR-0005 §11, regla dura (D-37): sin `bytes_total` no hay `percent`.

    `bytes_total == 0` cae también en `None` y no en una división por cero
    disimulada: un total de cero bytes es un dato degenerado, no un progreso
    del 100 %.
    """
    if not bytes_total:
        return None
    return min(100.0, max(0.0, round(bytes_done / bytes_total * 100, 2)))


@dataclass(frozen=True, slots=True)
class JobProgress:
    """Progreso proyectado de un job `downloading` (spec m19 §2)."""

    bytes_done: int
    bytes_total: int | None
    percent: float | None
    phase: str | None
    attempt: int | None
    progress_seq: int | None


def project_job_progress(
    *,
    state: JobState,
    bytes_done: int,
    bytes_total: int | None,
    phase: JobPhase | None,
    current_attempt: int | None,
    notice: ProgressNotice | None,
) -> JobProgress:
    persisted_phase = phase.value if isinstance(phase, JobPhase) else None
    if (
        notice is None
        or state is not JobState.DOWNLOADING
        or current_attempt is None
        or notice.attempt_no != current_attempt
    ):
        return JobProgress(
            bytes_done=bytes_done,
            bytes_total=bytes_total,
            percent=percent_of(bytes_done, bytes_total),
            phase=persisted_phase,
            attempt=current_attempt,
            progress_seq=None,
        )
    merged_total = notice.bytes_total if notice.bytes_total is not None else bytes_total
    merged_done = notice.bytes_done
    if merged_total is not None:
        merged_done = min(merged_done, merged_total)
    merged_done = max(merged_done, bytes_done)
    return JobProgress(
        bytes_done=merged_done,
        bytes_total=merged_total,
        percent=percent_of(merged_done, merged_total),
        phase=notice.phase.value,
        attempt=notice.attempt_no,
        progress_seq=notice.seq,
    )


async def live_progress_of_own_jobs(
    connection: AsyncConnection,
    jobs: Mapping[uuid.UUID, store.OwnActiveJob],
    progress_cache: ProgressCache | None,
) -> dict[uuid.UUID, OwnJobProgress]:
    """`OwnJobProgress` por pista de los jobs propios, con el aviso en memoria
    aplicado bajo las reglas SA-1 y con `phase`/`state` rellenos.

    Lee los intentos en la **misma conexión** (la foto de `versioned_read`) y
    descarta de la caché los jobs que ya no están `downloading`.
    """
    if not jobs:
        return {}
    current_attempts: Mapping[uuid.UUID, int] = {}
    if progress_cache is not None:
        current_attempts = await store.read_current_attempts(
            connection, job_ids=[job.job_id for job in jobs.values()]
        )
    result: dict[uuid.UUID, OwnJobProgress] = {}
    for track_id, job in jobs.items():
        notice = None if progress_cache is None else progress_cache.get(job.job_id)
        projected = project_job_progress(
            state=job.state,
            bytes_done=job.progress.bytes_done,
            bytes_total=job.progress.bytes_total,
            phase=job.phase,
            current_attempt=current_attempts.get(job.job_id),
            notice=notice,
        )
        if progress_cache is not None and job.state is not JobState.DOWNLOADING:
            progress_cache.discard(job.job_id)
        result[track_id] = OwnJobProgress(
            bytes_done=projected.bytes_done,
            bytes_total=projected.bytes_total,
            phase=projected.phase,
            state=job.state.value,
        )
    return result


