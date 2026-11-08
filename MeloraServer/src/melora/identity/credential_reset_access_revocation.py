"""Revocar los resets de credencial que un cambio de acceso deja sin sentido (M24a-4 S5a, ADR-0039 §3 A3).

Gemela de `invitation_issuer_revocation`: la llaman desactivar, cambiar rol y cambiar permisos **en su misma
transacción**, con las filas de `app_user` ya bloqueadas y el cambio ya escrito (orden usuario -> reset, el mismo
que usa el canje). Lo que revocan es lo que la revalidación del canje rechazaría (`credential_reset_redeem`).

- Desactivar o cambiar el rol de un usuario: el ADR revoca **sin condiciones** los resets pendientes *sobre* él y
  los que él *emitió*.
- Cambiar permisos: sólo los que el usuario *emitió*, y sólo si ya no tiene `users.manage` (el canje exige que el
  emisor lo conserve). Un reset *sobre* él no depende de sus permisos.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditTargetUser,
    ChangeSummary,
    CredentialResetRevokeCause,
)
from melora.audit.store import record
from melora.identity.permissions import Permission, Role

# `now()` de la base, el mismo reloj que el canje: con el de la aplicación, un desfase dejaría sin revocar un reset
# que el canje aún acepta.
# Vivo = no revocado, no consumido y no caducado (una revocación de algo que ya no sirve no merece rastro).
# El objetivo del reset (`user_id`) es quien sale en la auditoría, tanto si es el usuario cambiado como si no.
_REVOKE_ON_OR_ISSUED_BY_SQL = text(
    "UPDATE credential_reset SET revoked_at = now() "
    "WHERE (user_id = :user_id OR created_by_user_id = :user_id) "
    "AND revoked_at IS NULL AND used_at IS NULL AND expires_at > now() "
    "RETURNING user_id, (SELECT display_name FROM app_user WHERE id = credential_reset.user_id) AS display_name, "
    "(SELECT role FROM app_user WHERE id = credential_reset.user_id) AS role"
)
_REVOKE_ISSUED_BY_SQL = text(
    "UPDATE credential_reset SET revoked_at = now() "
    "WHERE created_by_user_id = :user_id "
    "AND revoked_at IS NULL AND used_at IS NULL AND expires_at > now() "
    "RETURNING user_id, (SELECT display_name FROM app_user WHERE id = credential_reset.user_id) AS display_name, "
    "(SELECT role FROM app_user WHERE id = credential_reset.user_id) AS role"
)


async def revoke_credential_resets_on_or_issued_by(
    connection: AsyncConnection, *, user_id: UUID, actor: AuditActor
) -> int:
    """Desactivación o cambio de rol: revoca los pendientes sobre `user_id` y los que emitió; devuelve cuántos."""
    return await _revoke(connection, _REVOKE_ON_OR_ISSUED_BY_SQL, user_id, actor)


async def revoke_credential_resets_issued_without_authority(
    connection: AsyncConnection,
    *,
    issuer_id: UUID,
    issuer_effective_permissions: frozenset[Permission],
    actor: AuditActor,
) -> int:
    """Cambio de permisos: si el emisor ya no tiene `users.manage`, revoca los que emitió; si lo conserva, nada."""
    if Permission.USERS_MANAGE in issuer_effective_permissions:
        return 0
    return await _revoke(connection, _REVOKE_ISSUED_BY_SQL, issuer_id, actor)


async def _revoke(connection: AsyncConnection, statement: object, user_id: UUID, actor: AuditActor) -> int:
    revoked = (await connection.execute(statement, {"user_id": user_id})).mappings().all()  # type: ignore[call-overload]
    for row in revoked:
        # `record` y no `best_effort_audit`: una revocación sin rastro no debe poder existir.
        await record(
            connection,
            AuditEntry(
                action=AuditAction.USERS_CREDENTIAL_RESET_REVOKED,
                outcome=AuditOutcome.SUCCEEDED,
                actor=actor,
                target_user=AuditTargetUser(
                    user_id=row["user_id"], display_name=row["display_name"], role=Role(row["role"])
                ),
                change_summary=ChangeSummary.credential_reset_revoked(CredentialResetRevokeCause.ACCESS_CHANGED),
            ),
        )
    return len(revoked)
