"""Cuántas descargas corren a la vez, cambiado por un admin (M24c-3 S4a, spec m24c §3.3 a §3.5).

Escribe `acquisition_scheduler.max_parallel_jobs` (fila singleton, `id = 1`; la base lo acota a
1..4 con un `CHECK`). Rige desde la siguiente reclamación del worker; bajarlo no aborta lo que ya
corre. El aviso en tiempo real lo da el disparador de la 0066 al confirmar: aquí no se emite nada.

Mismo valor que el vigente: no hay `UPDATE` ni auditoría. Cuando sí cambia, el rastro se escribe
con `record` (estricto) en la misma transacción: sin rastro no hay cambio.
"""

from __future__ import annotations

from typing import TypeGuard
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.admin_actor import require_active_with
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import AuditAction, AuditEntry, AuditOutcome, ChangeSummary
from melora.audit.store import record
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Permission
from melora.platform.errors import DatabaseUnavailableError

#: Rango que acepta el contrato; es el mismo del `CHECK` de la 0067 y el que se devuelve como `max_parallel_jobs_limit`.
MIN_PARALLEL_JOBS = 1
MAX_PARALLEL_JOBS_LIMIT = 4

# La reclamación del worker actualiza esta misma fila bajo su lock; esperar más que lo que
# dura una reclamación es un fallo visible (`55P03`, que sale como `DatabaseUnavailableError`).
_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '5s'")
_CURRENT_SQL = text("SELECT max_parallel_jobs FROM acquisition_scheduler WHERE id = 1 FOR UPDATE")
_UPDATE_SQL = text("UPDATE acquisition_scheduler SET max_parallel_jobs = :value WHERE id = 1")


class MaxParallelJobsDeniedError(Exception):
    """El actor, ya con su fila bloqueada, no está activo o perdió `downloads.settings.manage`."""


def is_valid_max_parallel_jobs(value: object) -> TypeGuard[int]:
    """Un entero de verdad dentro del rango: `True` y `3.0` no lo son."""
    return type(value) is int and MIN_PARALLEL_JOBS <= value <= MAX_PARALLEL_JOBS_LIMIT


def max_parallel_jobs_body(value: int) -> dict[str, int]:
    return {"max_parallel_jobs": value, "max_parallel_jobs_limit": MAX_PARALLEL_JOBS_LIMIT}


class MaxParallelJobs:
    def __init__(self, engine: AsyncEngine, permission_store: PermissionStore) -> None:
        self._engine = engine
        self._permission_store = permission_store

    async def change(self, *, value: int, actor_user_id: UUID, actor_session_id: UUID) -> int:
        """Devuelve el valor vigente tras la llamada (el pedido, o el que ya había).

        Propaga `DatabaseUnavailableError` ante `lock_timeout`, fallo de base o de auditoría.
        Lanza `MaxParallelJobsDeniedError` si, con la fila del actor bloqueada, ya no está activo
        o perdió `downloads.settings.manage`. Orden de locks: `app_user` y luego
        `acquisition_scheduler`.
        """
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(_SET_LOCK_TIMEOUT)
                    await require_active_with(
                        connection,
                        self._permission_store,
                        actor_user_id,
                        Permission.DOWNLOADS_SETTINGS_MANAGE,
                        MaxParallelJobsDeniedError,
                    )
                    current = (await connection.execute(_CURRENT_SQL)).scalar_one()
                    if current == value:
                        return current
                    await connection.execute(_UPDATE_SQL, {"value": value})
                    actor = await load_audit_actor(
                        connection, user_id=actor_user_id, session_id=actor_session_id
                    )
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.DOWNLOADS_MAX_PARALLEL_JOBS_CHANGED,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            change_summary=ChangeSummary.max_parallel_jobs_changed(current, value),
                        ),
                    )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo cambiar el paralelismo: la base de datos no respondió o no se pudo auditar."
            ) from exc
        return value
