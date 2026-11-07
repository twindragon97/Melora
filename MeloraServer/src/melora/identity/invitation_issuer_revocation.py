"""Revocar las invitaciones pendientes de un emisor que pierde autoridad (M24a-3 S8a, ADR-0039 A4).

La llaman las operaciones de M24a-2 (desactivar, cambiar rol, cambiar permisos) **en su misma transacción**, con
la fila del usuario ya bloqueada y el cambio ya escrito: orden de bloqueo usuario -> invitaciones, el mismo que
usa `register`. Así un registro concurrente o ve la invitación viva y gana el bloqueo antes, o ya la ve revocada.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
    InvitationRevokeCause,
)
from melora.audit.store import record
from melora.identity.invitation_authority import issuer_can_offer
from melora.identity.permissions import Permission, Role

_SELECT_PENDING_SQL = text(
    "SELECT id, offered_role FROM invitation "
    "WHERE created_by_user_id = :issuer_id AND revoked_at IS NULL AND uses < max_uses AND expires_at > :now "
    "ORDER BY created_at, id FOR UPDATE"
)
_REVOKE_SQL = text(
    "UPDATE invitation SET revoked_at = :now WHERE id = ANY(CAST(:ids AS uuid[])) AND revoked_at IS NULL "
    "RETURNING id, offered_role"
)


async def revoke_invitations_issuer_cannot_offer(
    connection: AsyncConnection,
    *,
    issuer_id: UUID,
    issuer_status: str,
    issuer_role: Role,
    issuer_effective_permissions: frozenset[Permission],
    actor: AuditActor,
    now: datetime,
) -> int:
    """Revoca las pendientes del emisor que `issuer_can_offer` ya no admite; devuelve cuántas.

    Una auditoría `invitations.revoke` por invitación, con el administrador que hizo el cambio como actor.
    """
    pending = (await connection.execute(_SELECT_PENDING_SQL, {"issuer_id": issuer_id, "now": now})).mappings().all()
    doomed = [
        row["id"]
        for row in pending
        if not issuer_can_offer(
            issuer_status=issuer_status,
            issuer_role=issuer_role,
            issuer_effective_permissions=issuer_effective_permissions,
            offered_role=Role(row["offered_role"]),
        )
    ]
    if not doomed:
        return 0

    revoked = (await connection.execute(_REVOKE_SQL, {"ids": doomed, "now": now})).mappings().all()
    for row in revoked:
        # `record` y no `best_effort_audit`: una revocación sin rastro no debe poder existir.
        await record(
            connection,
            AuditEntry(
                action=AuditAction.INVITATIONS_REVOKE,
                outcome=AuditOutcome.SUCCEEDED,
                actor=actor,
                change_summary=ChangeSummary.invitation_revoked(
                    Role(row["offered_role"]), InvitationRevokeCause.ISSUER_LOST_AUTHORITY
                ),
                resource=AuditResource(AuditResourceType.INVITE, row["id"]),
            ),
        )
    return len(revoked)
