"""Proyección del progreso de un job: el aviso en memoria sobre lo persistido (M19 S7a).

Una sola definición de las reglas SA-1 para `GET /me/downloads?view=rows` y para
las filas de las listas (playlist, Liked, álbum, búsqueda, historial...): el aviso
en memoria sólo manda si el job está `downloading` en la base y `notice.attempt_no`
es el intento **abierto** de la base. `NOTIFY` no está autenticado, así que el
aviso se trata como dato hostil: no puede bajar lo persistido, no cambia un
`bytes_total` persistido, no puede hacer retroceder la fase y `bytes_done` nunca
supera `bytes_total`.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition import store
from melora.acquisition.models import JobPhase, JobState, OwnJobProgress, is_paused_by_you
from melora.realtime.listener import ProgressNotice
from melora.realtime.progress_cache import ProgressCache

_PHASE_ORDER: Mapping[JobPhase, int] = {
    JobPhase.PROBING: 0,
    JobPhase.FETCHING: 1,
    JobPhase.POSTPROCESSING: 2,
    JobPhase.INGESTING: 3,
}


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
    speed_bps: int | None = None
    eta_s: int | None = None


# M16 §1.2: una descarga parada deja de avisar (el worker sólo avisa cuando
# llegan bytes), así que una velocidad más vieja que esto ya no es actual.
SPEED_STALE_S = 5.0


def eta_seconds(bytes_done: int, bytes_total: int | None, speed_bps: int | None) -> int | None:
    """`ceil((total - hecho) / velocidad)`; `None` sin total (D-37) o sin velocidad."""
    if not bytes_total or not speed_bps:
        return None
    return math.ceil(max(0, bytes_total - bytes_done) / speed_bps)


def _persisted_progress(
    bytes_done: int, bytes_total: int | None, phase: str | None, attempt: int | None
) -> JobProgress:
    return JobProgress(
        bytes_done=bytes_done,
        bytes_total=bytes_total,
        percent=percent_of(bytes_done, bytes_total),
        phase=phase,
        attempt=attempt,
        progress_seq=None,
    )


def project_job_progress(
    *,
    state: JobState,
    bytes_done: int,
    bytes_total: int | None,
    phase: JobPhase | None,
    current_attempt: int | None,
    notice: ProgressNotice | None,
    notice_age_s: float | None = None,
    is_paused_by_me: bool = False,
) -> JobProgress:
    """`current_attempt` es el intento abierto de la base, o `None` si no hay.

    `notice_age_s`: segundos desde que llegó el aviso (`None` = recién llegado).
    `is_paused_by_me`: el solicitante lo tiene en «Paused by you»; el job real
    puede seguir descargando para otro usuario y su velocidad no es suya (§8).
    """
    persisted_phase = phase.value if isinstance(phase, JobPhase) else None
    persisted = _persisted_progress(bytes_done, bytes_total, persisted_phase, current_attempt)
    if (
        notice is None
        or state is not JobState.DOWNLOADING
        or current_attempt is None
        or notice.attempt_no != current_attempt
        or notice.bytes_done < bytes_done
    ):
        return persisted
    if bytes_total:
        merged_total: int | None = bytes_total
    else:
        merged_total = notice.bytes_total or None
    merged_done = max(notice.bytes_done, bytes_done)
    if merged_total is not None:
        merged_total = max(merged_total, bytes_done)
        merged_done = min(merged_done, merged_total)
    merged_phase = _forward_phase(phase, notice.phase)
    is_stale = notice_age_s is not None and notice_age_s > SPEED_STALE_S
    speed_bps = (
        None
        if is_paused_by_me or is_stale or merged_phase is not JobPhase.FETCHING
        else notice.speed_bps
    )
    return JobProgress(
        bytes_done=merged_done,
        bytes_total=merged_total,
        percent=percent_of(merged_done, merged_total),
        phase=merged_phase.value,
        attempt=notice.attempt_no,
        progress_seq=notice.seq,
        speed_bps=speed_bps,
        eta_s=eta_seconds(merged_done, merged_total, speed_bps),
    )


def _forward_phase(persisted: JobPhase | None, from_notice: JobPhase) -> JobPhase:
    if persisted is not None and _PHASE_ORDER[from_notice] < _PHASE_ORDER[persisted]:
        return persisted
    return from_notice


async def read_attempts_of_cached_jobs(
    connection: AsyncConnection,
    job_ids: Sequence[uuid.UUID],
    progress_cache: ProgressCache | None,
) -> dict[uuid.UUID, store.JobAttempts]:
    """Los intentos de los jobs que tienen aviso en la caché, en la foto de
    `connection`. Sin caché o con la caché vacía no consulta nada (R8-5)."""
    if progress_cache is None or len(progress_cache) == 0:
        return {}
    cached_job_ids = [job_id for job_id in job_ids if progress_cache.get(job_id) is not None]
    return await store.read_job_attempts(connection, job_ids=cached_job_ids)


def discard_settled_notice(
    progress_cache: ProgressCache | None,
    *,
    job_id: uuid.UUID,
    state: JobState,
    attempts: store.JobAttempts | None,
) -> None:
    """Borra el aviso de un job que la foto ya no ve `downloading`, salvo que la
    foto vaya por detrás del aviso: si el aviso es de un intento posterior al
    último que ve la foto, el worker ya emite el siguiente intento y el aviso
    sigue siendo válido (A8-F3).

    Un aviso con `attempt_no` más de uno por encima del último intento de la foto
    no es el «siguiente intento» de nadie (el worker abre el intento `latest + 1`),
    así que se descarta también: si no, un aviso con un intento enorme se quedaría
    hasta que el LRU lo expulse. Sin intentos en la foto, `latest` es 0.
    """
    if progress_cache is None or state is JobState.DOWNLOADING:
        return
    notice = progress_cache.get(job_id)
    if notice is None:
        return
    latest = 0 if attempts is None else attempts.latest
    if notice.attempt_no <= latest or notice.attempt_no > latest + 1:
        progress_cache.discard(job_id)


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
    attempts_by_job = await read_attempts_of_cached_jobs(
        connection, [job.job_id for job in jobs.values()], progress_cache
    )
    result: dict[uuid.UUID, OwnJobProgress] = {}
    for track_id, job in jobs.items():
        attempts = attempts_by_job.get(job.job_id)
        notice = None if progress_cache is None else progress_cache.get(job.job_id)
        projected = project_job_progress(
            state=job.state,
            bytes_done=job.progress.bytes_done,
            bytes_total=job.progress.bytes_total,
            phase=job.phase,
            current_attempt=None if attempts is None else attempts.open,
            notice=notice,
            notice_age_s=None if progress_cache is None else progress_cache.age_of(job.job_id),
            is_paused_by_me=is_paused_by_you(job.requester_state, job.state),
        )
        discard_settled_notice(progress_cache, job_id=job.job_id, state=job.state, attempts=attempts)
        result[track_id] = OwnJobProgress(
            bytes_done=projected.bytes_done,
            bytes_total=projected.bytes_total,
            phase=projected.phase,
            state=job.state.value,
            speed_bps=projected.speed_bps,
            eta_s=projected.eta_s,
        )
    return result
