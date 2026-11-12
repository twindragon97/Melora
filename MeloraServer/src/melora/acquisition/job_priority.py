"""«Download next» y «Remove priority» de un job, por un admin (M24c-7 S8c, spec m24c §7.3 a §7.5).

Escribe SOLO `acquisition_job.admin_priority` (1 o NULL). Nunca `state` ni nada más: las versiones
de descarga de los usuarios no se mueven (los disparadores de la 0033/0034 no vigilan esa columna).
Ya en el valor pedido: ni `UPDATE` ni auditoría. Cuando cambia, el rastro (estricto) va en la misma
transacción: sin rastro no hay cambio.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.admin_actor import require_active_with
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
)
from melora.audit.store import record
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission
from melora.platform.errors import DatabaseUnavailableError

#: Estados en los que se puede subir un job: aún no ha empezado a descargarse.
_PRIORITISABLE_STATES = ("requested", "resolving", "queued")
#: Un solicitante pausado por el propio usuario cuenta: no contarlo filtraría esa pausa privada (D-345 Q5).
_LIVE_REQUESTER_STATES = ("active", "paused")

_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '5s'")
_JOB_SQL = text("SELECT state, admin_priority FROM acquisition_job WHERE id = :job_id FOR UPDATE")
_LIVE_REQUESTER_SQL = text(
    "SELECT EXISTS (SELECT 1 FROM job_requester WHERE job_id = :job_id AND state IN "
    + "(" + ", ".join(f"'{state}'" for state in _LIVE_REQUESTER_STATES) + "))"
)
_SET_SQL = text("UPDATE acquisition_job SET admin_priority = 1 WHERE id = :job_id")
_CLEAR_SQL = text("UPDATE acquisition_job SET admin_priority = NULL WHERE id = :job_id")


class JobPriorityDeniedError(Exception):
    """El actor, ya con su fila bloqueada, no está activo o perdió `downloads.queue.manage`."""


class JobNotFoundError(Exception):
    """No existe el job, o ningún usuario lo tiene vivo (no se distingue: no filtrar su existencia)."""


class JobNotQueuedError(Exception):
    """Sólo se sube un job que aún no empezó a descargarse."""


@dataclass(frozen=True, slots=True)
class JobPriorityResult:
    job_id: UUID
    prioritised: bool


class JobPriority:
    def __init__(self, engine: AsyncEngine, permission_store: PermissionStore) -> None:
        self._engine = engine
        self._permission_store = permission_store

    async def set(
        self, *, actor_user_id: UUID, actor_session_id: UUID, job_id: UUID
    ) -> JobPriorityResult:
        """Sube el job. Lanza `JobNotFoundError`, `JobNotQueuedError` o `JobPriorityDeniedError`."""
        return await self._change(actor_user_id, actor_session_id, job_id, prioritise=True)

    async def clear(
        self, *, actor_user_id: UUID, actor_session_id: UUID, job_id: UUID
    ) -> JobPriorityResult:
        """Quita la prioridad, en cualquier estado del job (también descargando o validando)."""
        return await self._change(actor_user_id, actor_session_id, job_id, prioritise=False)

    async def _change(
        self, actor_user_id: UUID, actor_session_id: UUID, job_id: UUID, *, prioritise: bool
    ) -> JobPriorityResult:
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(_SET_LOCK_TIMEOUT)
                    await require_active_with(
                        connection,
                        self._permission_store,
                        actor_user_id,
                        Permission.DOWNLOADS_QUEUE_MANAGE,
                        JobPriorityDeniedError,
                    )
                    job = (
                        await connection.execute(_JOB_SQL, {"job_id": job_id})
                    ).mappings().first()
                    if job is None:
                        raise JobNotFoundError(str(job_id))
                    has_live_requester = (
                        await connection.execute(_LIVE_REQUESTER_SQL, {"job_id": job_id})
                    ).scalar_one()
                    if not has_live_requester:
                        raise JobNotFoundError(str(job_id))
                    if prioritise and job["state"] not in _PRIORITISABLE_STATES:
                        raise JobNotQueuedError(str(job_id))
                    # Cualquier valor no nulo cuenta como priorizado (la reclamación ordena por él), así que
                    # quitar la prioridad de un job con otro valor no puede quedarse en un no-op.
                    already = job["admin_priority"] is not None
                    if already == prioritise:
                        return JobPriorityResult(job_id=job_id, prioritised=prioritise)
                    await connection.execute(
                        _SET_SQL if prioritise else _CLEAR_SQL, {"job_id": job_id}
                    )
                    actor = await load_audit_actor(
                        connection, user_id=actor_user_id, session_id=actor_session_id
                    )
                    await record(
                        connection,
                        AuditEntry(
                            action=(
                                AuditAction.DOWNLOADS_JOB_PRIORITISED
                                if prioritise
                                else AuditAction.DOWNLOADS_JOB_PRIORITY_REMOVED
                            ),
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            resource=AuditResource(AuditResourceType.ACQUISITION_JOB, job_id),
                            change_summary=ChangeSummary.empty(),
                        ),
                    )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo cambiar la prioridad: la base de datos no respondió o no se pudo auditar."
            ) from exc
        return JobPriorityResult(job_id=job_id, prioritised=prioritise)
