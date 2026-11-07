"""Listar y revocar invitaciones (M24a-3 S3b, spec m24a-users §4.3, ADR-0039 §2).

`GET` y `DELETE /api/v1/admin/invitations`. Un Admin sólo ve y revoca las suyas; el Owner, todas. El rol de
quien actúa se lee de base dentro de la transacción, no de la sesión.

Revocar es una operación restrictiva: con el diario caído **no** se bloquea (como deshabilitar una cuenta), y
como no escribe ningún `kind` en el diario no hay `preflight`, `stage` ni `flush`. La auditoría sí va en la
misma transacción que el `UPDATE`. Listar no toca el diario.

Nunca sale el código ni su hash: la lista sólo proyecta las columnas de `_LIST_SQL`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
    InvitationRevokeCause,
)
from melora.audit.store import record
from melora.identity.invitation_authority import ACTIVE_STATUS
from melora.identity.permissions import Role
from melora.platform.errors import DatabaseUnavailableError

_SELECT_ACTOR_ROLE_SQL = text("SELECT role, status FROM app_user WHERE id = :user_id FOR SHARE")

# Las tres condiciones de «pendiente» son las mismas en la lista y en la revocación.
_PENDING = "i.revoked_at IS NULL AND i.uses < i.max_uses AND i.expires_at > :now"

_LIST_SQL = text(
    "SELECT i.id, i.offered_role, i.created_by_user_id, u.display_name, i.created_at, i.expires_at, "
    "i.link_base_url "
    "FROM invitation i JOIN app_user u ON u.id = i.created_by_user_id "
    f"WHERE {_PENDING} "
    "ORDER BY i.created_at DESC, i.id"
)
_LIST_OWN_SQL = text(
    "SELECT i.id, i.offered_role, i.created_by_user_id, u.display_name, i.created_at, i.expires_at, "
    "i.link_base_url "
    "FROM invitation i JOIN app_user u ON u.id = i.created_by_user_id "
    f"WHERE {_PENDING} AND i.created_by_user_id = :actor_id "
    "ORDER BY i.created_at DESC, i.id"
)
_REVOKE_SQL = text(
    "UPDATE invitation i SET revoked_at = :now "
    "WHERE i.id = :invitation_id AND i.revoked_at IS NULL AND i.uses < i.max_uses AND i.expires_at > :now "
    "RETURNING i.offered_role"
)
_REVOKE_OWN_SQL = text(
    "UPDATE invitation i SET revoked_at = :now "
    "WHERE i.id = :invitation_id AND i.revoked_at IS NULL AND i.uses < i.max_uses AND i.expires_at > :now "
    "AND i.created_by_user_id = :actor_id "
    "RETURNING i.offered_role"
)


@dataclass(frozen=True, slots=True)
class PendingInvitation:
    id: UUID
    role: Role
    created_by_user_id: UUID
    created_by_display_name: str
    created_at: datetime
    expires_at: datetime
    link_base_url: str


class InvitationManageService:
    """Una instancia por proceso `api`."""

    def __init__(self, *, engine: AsyncEngine, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def list_pending(self, *, actor_id: UUID) -> list[PendingInvitation]:
        now = self._now()
        try:
            async with self._engine.connect() as connection:
                actor_role = await self._actor_role(connection, actor_id)
                if actor_role is None:
                    return []
                if actor_role is Role.OWNER:
                    result = await connection.execute(_LIST_SQL, {"now": now})
                else:
                    result = await connection.execute(_LIST_OWN_SQL, {"now": now, "actor_id": actor_id})
                rows = result.mappings().all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudieron listar las invitaciones: la base de datos no respondió."
            ) from exc
        return [
            PendingInvitation(
                id=row["id"],
                role=Role(row["offered_role"]),
                created_by_user_id=row["created_by_user_id"],
                created_by_display_name=row["display_name"],
                created_at=row["created_at"],
                expires_at=row["expires_at"],
                link_base_url=row["link_base_url"],
            )
            for row in rows
        ]

    async def revoke(self, *, actor_id: UUID, session_id: UUID, invitation_id: UUID) -> bool:
        """`True` si se revocó; `False` si no existe, ya no está pendiente o no es del Admin (mismo caso)."""
        now = self._now()
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    actor_role = await self._actor_role(connection, actor_id)
                    if actor_role is None:
                        return False
                    if actor_role is Role.OWNER:
                        result = await connection.execute(
                            _REVOKE_SQL, {"now": now, "invitation_id": invitation_id}
                        )
                    else:
                        result = await connection.execute(
                            _REVOKE_OWN_SQL,
                            {"now": now, "invitation_id": invitation_id, "actor_id": actor_id},
                        )
                    revoked = result.mappings().first()
                    if revoked is None:
                        return False
                    actor = await load_audit_actor(connection, user_id=actor_id, session_id=session_id)
                    # `record` y no `best_effort_audit`: una revocación sin rastro no debe poder existir.
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.INVITATIONS_REVOKE,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            change_summary=ChangeSummary.invitation_revoked(
                                Role(revoked["offered_role"]), InvitationRevokeCause.MANUAL
                            ),
                            resource=AuditResource(AuditResourceType.INVITE, invitation_id),
                        ),
                    )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo revocar la invitación: la base de datos no respondió."
            ) from exc
        return True

    @staticmethod
    async def _actor_role(connection: object, actor_id: UUID) -> Role | None:
        row = (await connection.execute(_SELECT_ACTOR_ROLE_SQL, {"user_id": actor_id})).mappings().first()  # type: ignore[attr-defined]
        # Un actor que no está activo se trata como sin rol (coherente con crear).
        if row is None or row["status"] != ACTIVE_STATUS:
            return None
        return Role(row["role"])
