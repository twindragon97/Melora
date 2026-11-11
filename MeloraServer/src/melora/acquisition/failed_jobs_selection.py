"""Seleccion bloqueada de los jobs fallidos a reintentar (M24c-6 §6.2 y §6.3.1, Decision 3).

Usa los mismos fragmentos de `failed_predicate` que las cifras de la cola admin, para que el
`expected` del POST case con el numero que ve el admin. Orden de bloqueos (ADR-0028 §2.5): la
clave 5 de cada usuario, ordenados, y despues las filas de job; los caminos de usuario toman en
ese mismo orden, asi que no hay ciclos.

En `job_requester` nunca se usa `fulfilled`: un solicitante vivo es `active` o `paused`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.failed_predicate import COUNTED_RETRYABLE_FAILED_SQL, TRACK_UNAVAILABLE_SQL
from melora.acquisition.store import lock_active_request_quota

MAX_RETRY_JOBS = 1000


class RetryTooManyError(Exception):
    """Mas de `MAX_RETRY_JOBS` jobs reintentables en una llamada (422 `downloads.retry_too_many`)."""


class RetryCountChangedError(Exception):
    """Al bloquear, el conjunto ya no es el confirmado (409 `downloads.retry_count_changed`)."""

    def __init__(self, retryable_failed: int) -> None:
        super().__init__(f"retryable_failed={retryable_failed}")
        self.retryable_failed = retryable_failed


@dataclass(frozen=True, slots=True)
class RetryJob:
    id: uuid.UUID
    track_id: uuid.UUID
    variant_key: str


@dataclass(frozen=True, slots=True)
class RetrySelection:
    jobs: tuple[RetryJob, ...]
    requester_rows: int


# Una fila por par (job, solicitante vivo). El LEFT JOIN conserva un job reintentable sin
# solicitante vivo, para que el numero de jobs case siempre con el de la cola admin.
_PAIRS_SQL = text(
    "SELECT p.id AS job_id, p.track_id, p.variant_key, r.user_id "
    "FROM ("
    "  SELECT j.id, j.track_id, j.variant_key, j.state, j.failure_class, "
    "    coalesce(bool_or(jr.state <> 'cancelled'), false) AS has_non_cancelled_requester, "
    f"    {TRACK_UNAVAILABLE_SQL} AS track_unavailable "
    "  FROM acquisition_job j LEFT JOIN job_requester jr ON jr.job_id = j.id "
    "  WHERE j.state = 'failed' "
    "  GROUP BY j.id"
    ") p "
    "LEFT JOIN (SELECT job_id, user_id FROM job_requester WHERE state IN ('active', 'paused')) r "
    "  ON r.job_id = p.id "
    f"WHERE {COUNTED_RETRYABLE_FAILED_SQL} "
    "ORDER BY p.id, r.user_id"
)

_LOCK_JOBS_SQL = text(
    "SELECT id FROM acquisition_job WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"
)


async def _read_pairs(connection: AsyncConnection) -> list:
    return list((await connection.execute(_PAIRS_SQL)).all())


def _pair_set(rows: list) -> set[tuple[uuid.UUID, uuid.UUID | None]]:
    return {(row.job_id, row.user_id) for row in rows}


def _job_count(rows: list) -> int:
    return len({row.job_id for row in rows})


async def lock_retryable_failed_jobs(connection: AsyncConnection, *, expected: int) -> RetrySelection:
    first = await _read_pairs(connection)
    if not first:
        if expected == 0:
            return RetrySelection(jobs=(), requester_rows=0)
        raise RetryCountChangedError(retryable_failed=0)
    if _job_count(first) > MAX_RETRY_JOBS:
        raise RetryTooManyError
    # Con el conjunto ya distinto del confirmado no se toma ninguna clave 5 ni fila de job: el 422
    # va antes que el 409 porque el tope es una propiedad del conjunto, no de lo que vio el admin.
    if _job_count(first) != expected:
        raise RetryCountChangedError(retryable_failed=_job_count(first))

    user_ids = sorted({row.user_id for row in first if row.user_id is not None})
    for user_id in user_ids:
        await lock_active_request_quota(connection, user_id=user_id)
    job_ids = sorted({row.job_id for row in first})
    await connection.execute(_LOCK_JOBS_SQL, {"ids": job_ids})

    # Sentencia nueva: un FOR UPDATE que esperó no reevalúa el EXISTS sobre job_requester.
    second = await _read_pairs(connection)
    if _pair_set(second) != _pair_set(first) or _job_count(second) != expected:
        raise RetryCountChangedError(retryable_failed=_job_count(second))

    jobs = {row.job_id: RetryJob(row.job_id, row.track_id, row.variant_key) for row in second}
    return RetrySelection(
        jobs=tuple(jobs[job_id] for job_id in sorted(jobs)),
        requester_rows=sum(1 for row in second if row.user_id is not None),
    )
