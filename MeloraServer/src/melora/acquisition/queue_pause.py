"""Pausa global de la cola de descargas, por un admin (M24c-2 S3b-1, spec m24c §2.3 a §2.6).

Escribe `acquisition_scheduler.admin_paused_at/_by` (fila singleton, `id = 1`). No toca
jobs (lo que ya descarga termina), ni `user_scheduler_state`, ni `brake_*`. El aviso
en tiempo real lo da el disparador de la 0066 al confirmar: aquí no se emite nada.

Idempotente: pausar lo pausado o reanudar lo no pausado no reescribe quién ni cuándo y
**no audita**. La guarda va en el `WHERE` del `UPDATE`, no en una lectura previa: así dos
peticiones simultáneas no pueden ganar las dos. Cuando sí hay transición, el rastro se
escribe con `record` (estricto) en la misma transacción: sin rastro no hay cambio.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import AuditAction, AuditEntry, AuditOutcome, ChangeSummary
from melora.audit.store import record
from melora.identity.permission_store import ACTIVE_STATUS, PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role, has_permission
from melora.platform.errors import DatabaseUnavailableError

# La reclamación del worker actualiza esta misma fila bajo su lock; esperar más que lo que
# dura una reclamación es un fallo visible (`55P03`, que sale como `DatabaseUnavailableError`).
_SET_LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '5s'")

# Se bloquea al actor antes que al planificador: es el orden de locks de M24a (`app_user` primero).
_LOCK_ACTOR_SQL = text("SELECT role, status FROM app_user WHERE id = :user_id FOR UPDATE")
_PAUSE_SQL = text(
    "UPDATE acquisition_scheduler SET admin_paused_at = now(), admin_paused_by = :actor "
    "WHERE id = 1 AND admin_paused_at IS NULL RETURNING admin_paused_at"
)
# La subconsulta `FOR UPDATE` toma el lock y lee el `admin_paused_at` vigente, que el
# `SET ... NULL` destruiría. `greatest(0, ...)` por si el reloj de la base retrocede.
_RESUME_SQL = text(
    "UPDATE acquisition_scheduler AS s SET admin_paused_at = NULL, admin_paused_by = NULL "
    "FROM (SELECT admin_paused_at AS previous_paused_at FROM acquisition_scheduler "
    "      WHERE id = 1 FOR UPDATE) AS before "
    "WHERE s.id = 1 AND s.admin_paused_at IS NOT NULL "
    "RETURNING greatest(0, floor(extract(epoch FROM now() - before.previous_paused_at)))::int "
    "AS paused_for_s"
)
# `LEFT JOIN`: la cuenta que pausó pudo borrarse después (`actor_exists` falso).
_STATE_SQL = text(
    "SELECT s.admin_paused_at, s.admin_paused_by, u.display_name, (u.id IS NOT NULL) AS actor_exists "
    "FROM acquisition_scheduler s LEFT JOIN app_user u ON u.id = s.admin_paused_by "
    "WHERE s.id = 1"
)


class QueuePauseDeniedError(Exception):
    """El actor, ya con su fila bloqueada, no está activo o perdió `downloads.queue.manage`."""


@dataclass(frozen=True, slots=True)
class PausedBy:
    user_id: UUID
    #: `None` si la cuenta ya no existe.
    display_name: str | None


@dataclass(frozen=True, slots=True)
class QueuePauseState:
    paused_at: datetime | None
    #: `None` si no está en pausa, o si la pausa es anterior a la 0067 y no guardó quién.
    paused_by: PausedBy | None


def queue_pause_body(state: QueuePauseState) -> dict[str, object]:
    """El objeto `pause` de §1.3."""
    paused_by: dict[str, object] | None = None
    if state.paused_by is not None:
        if state.paused_by.display_name is None:
            paused_by = {"deleted": True}
        else:
            paused_by = {
                "user_id": str(state.paused_by.user_id),
                "display_name": state.paused_by.display_name,
            }
    return {
        "paused": state.paused_at is not None,
        "paused_at": state.paused_at.isoformat() if state.paused_at else None,
        "paused_by": paused_by,
    }


class QueuePause:
    def __init__(self, engine: AsyncEngine, permission_store: PermissionStore) -> None:
        self._engine = engine
        self._permission_store = permission_store

    async def pause(self, *, actor_user_id: UUID, actor_session_id: UUID) -> QueuePauseState:
        return await self._apply(
            _PAUSE_SQL,
            AuditAction.DOWNLOADS_QUEUE_PAUSED,
            lambda _transition: ChangeSummary.empty(),
            actor_user_id,
            actor_session_id,
        )

    async def resume(self, *, actor_user_id: UUID, actor_session_id: UUID) -> QueuePauseState:
        return await self._apply(
            _RESUME_SQL,
            AuditAction.DOWNLOADS_QUEUE_RESUMED,
            lambda transition: ChangeSummary.queue_resumed(int(transition["paused_for_s"])),
            actor_user_id,
            actor_session_id,
        )

    async def _apply(
        self, update_sql, action, summary_of, actor_user_id: UUID, actor_session_id: UUID
    ) -> QueuePauseState:
        """Propaga `DatabaseUnavailableError` ante `lock_timeout`, fallo de base o de auditoría.

        Lanza `QueuePauseDeniedError` si, con la fila del actor bloqueada, ya no está activo o
        perdió `downloads.queue.manage`: la guarda de la ruta leyó en otra conexión y en el hueco
        el Owner pudo desactivarlo o degradarlo. Orden de locks: `app_user` y luego
        `acquisition_scheduler`.
        """
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(_SET_LOCK_TIMEOUT)
                    await self._require_active_manager(connection, actor_user_id)
                    transition = (
                        await connection.execute(update_sql, {"actor": actor_user_id})
                    ).mappings().first()
                    if transition is not None:
                        actor = await load_audit_actor(
                            connection, user_id=actor_user_id, session_id=actor_session_id
                        )
                        await record(
                            connection,
                            AuditEntry(
                                action=action,
                                outcome=AuditOutcome.SUCCEEDED,
                                actor=actor,
                                change_summary=summary_of(transition),
                            ),
                        )
                    row = (await connection.execute(_STATE_SQL)).mappings().one()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo cambiar la pausa de la cola: la base de datos no respondió o no se pudo auditar."
            ) from exc
        return pause_state_of(row)

    async def _require_active_manager(self, connection: AsyncConnection, actor_user_id: UUID) -> None:
        actor_row = (
            await connection.execute(_LOCK_ACTOR_SQL, {"user_id": actor_user_id})
        ).mappings().first()
        if actor_row is None or actor_row["status"] != ACTIVE_STATUS:
            raise QueuePauseDeniedError
        try:
            effective = await self._permission_store.load(
                actor_user_id, Role(actor_row["role"]), connection=connection
            )
        except UnknownUserError as exc:
            raise QueuePauseDeniedError from exc
        if not has_permission(effective.permissions, Permission.DOWNLOADS_QUEUE_MANAGE):
            raise QueuePauseDeniedError


def pause_state_of(row: object) -> QueuePauseState:
    """Fila con `admin_paused_at`, `admin_paused_by`, `display_name`, `actor_exists` (ver `_STATE_SQL`)."""
    paused_by_id = row["admin_paused_by"]  # type: ignore[index]
    paused_by = None
    if paused_by_id is not None:
        name = row["display_name"] if row["actor_exists"] else None  # type: ignore[index]
        paused_by = PausedBy(user_id=paused_by_id, display_name=name)
    return QueuePauseState(paused_at=row["admin_paused_at"], paused_by=paused_by)  # type: ignore[index]
