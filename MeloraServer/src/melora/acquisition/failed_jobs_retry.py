"""Reintento masivo de los jobs fallidos por un admin (M24c-6 S7e, spec m24c §6.3.1).

Compone en UNA transaccion las piezas ya probadas: la seleccion que bloquea (S7a/S7d), el
traslado de solicitantes de cada job fallido F a un job vivo (S7b), el reapuntado de los
items de lote y el recalculo del rango. Sin rastro no hay cambio: la auditoria (S7c, solo
conteos) va en la misma transaccion y es estricta.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import bulk_store, failed_jobs_selection, store
from melora.acquisition.admin_actor import require_active_with
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import AuditAction, AuditEntry, AuditOutcome, ChangeSummary
from melora.audit.store import record
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission
from melora.platform.errors import DatabaseUnavailableError

_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '5s'")


class FailedJobsRetryDeniedError(Exception):
    """El actor, ya con su fila bloqueada, no esta activo o perdio `downloads.queue.manage`."""


@dataclass(frozen=True, slots=True)
class FailedJobsRetryResult:
    retried_jobs: int
    #: Filas de solicitante movidas (no usuarios distintos), como cuenta la auditoria.
    requesters: int


class FailedJobsRetry:
    def __init__(self, engine: AsyncEngine, permission_store: PermissionStore) -> None:
        self._engine = engine
        self._permission_store = permission_store

    async def retry(
        self, *, actor_user_id: UUID, actor_session_id: UUID, expected: int
    ) -> FailedJobsRetryResult:
        """Errores de seleccion (`RetryTooManyError`, `RetryCountChangedError`) se propagan tal cual.

        Lanza `FailedJobsRetryDeniedError` si el actor ya no esta activo o no tiene el permiso, y
        `DatabaseUnavailableError` ante fallo de base o de auditoria. Orden de locks: `app_user`
        del actor y luego las claves 5 que toma la seleccion.
        """
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(_SET_LOCK_TIMEOUT)
                    await require_active_with(
                        connection,
                        self._permission_store,
                        actor_user_id,
                        Permission.DOWNLOADS_QUEUE_MANAGE,
                        FailedJobsRetryDeniedError,
                    )
                    selection = await failed_jobs_selection.lock_retryable_failed_jobs(
                        connection, expected=expected
                    )
                    if not selection.jobs:
                        return FailedJobsRetryResult(retried_jobs=0, requesters=0)
                    moved_rows = 0
                    for failed_job in selection.jobs:
                        moved_rows += await _retry_one(connection, failed_job)
                    actor = await load_audit_actor(
                        connection, user_id=actor_user_id, session_id=actor_session_id
                    )
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.DOWNLOADS_FAILED_JOBS_RETRIED,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            change_summary=ChangeSummary.failed_jobs_retried(
                                len(selection.jobs), moved_rows
                            ),
                        ),
                    )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo reintentar los fallidos: la base de datos no respondio o no se pudo auditar."
            ) from exc
        return FailedJobsRetryResult(retried_jobs=len(selection.jobs), requesters=moved_rows)


async def _retry_one(
    connection: AsyncConnection, failed_job: failed_jobs_selection.RetryJob
) -> int:
    """Devuelve las filas de solicitante movidas de `failed_job` a su job destino."""
    target_job_id = await store.create_job_if_absent(
        connection, track_id=failed_job.track_id, variant_key=failed_job.variant_key
    )
    if target_job_id is None:
        live_job = await store.find_live_job(
            connection, track_id=failed_job.track_id, variant_key=failed_job.variant_key
        )
        if live_job is None:
            # El job vivo que nos hizo perder terminó entre el choque y la lectura (el worker lo
            # cerró o su último solicitante canceló): ventana real y transitoria, como en M24c-5.
            raise DatabaseUnavailableError(
                "La convergencia perdió la carrera sin dejar un job vivo al que adjuntarse; "
                "es transitorio, vuelve a intentarlo."
            )
        target_job_id = live_job.id
    moved = await store.move_requesters_to_job(
        connection, from_job_id=failed_job.id, to_job_id=target_job_id
    )
    for user_id in moved.user_ids:
        await bulk_store.repoint_active_items_from_failed_jobs(
            connection,
            user_id=user_id,
            track_id=failed_job.track_id,
            variant_key=failed_job.variant_key,
            target_job_id=target_job_id,
        )
        await store.recompute_effective_rank(connection, user_id=user_id, job_ids=[target_job_id])
    return moved.row_count
