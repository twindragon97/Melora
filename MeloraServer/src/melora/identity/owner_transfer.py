"""Traspaso de Owner (M24a-6 S1a, spec m24a-users §7, ADR-0039 §8).

Servicio de `POST /api/v1/admin/users/{id}/owner-transfer`; la ruta (S1b) sólo traduce HTTP. La contraseña no
entra aquí: la verifica y sella `reauth_at` la ruta, fuera de la transacción (N5).

Clase B1: `owner_transferred` es expansiva: con el diario caído **no se empieza**.

Una transacción, en este orden (el índice único `ux_app_user_single_owner` de 0003 es incondicional sobre
`status`, así que promover antes de degradar lo violaría):

1. `FOR UPDATE` de las filas del Owner y del destino en orden de `id`; las reglas se revalidan con ellas.
2. Degradar al Owner actual a `admin`.
3. Promover al destino a `owner`.
4. `permissions_version += 1` en ambos (en los mismos `UPDATE`).
5. Sesiones y familias de refresh del **nuevo** Owner revocadas (ADR-0006 §2).
6. Resets de credencial pendientes sobre/emitidos por ambos, e invitaciones que el saliente ya no puede ofrecer.
7. Auditoría `owner.transfer` y `stage` del diario.
8. Avisos `pg_notify` (se entregan al confirmar); commit y, ya fuera, `flush` del diario.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Union
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditTargetUser,
    ChangeSummary,
)
from melora.audit.store import record
from melora.identity.account_events_notify import notify_permissions_changed, notify_sessions_revoked
from melora.identity.credential_reset_access_revocation import revoke_credential_resets_on_or_issued_by
from melora.identity.invitation_issuer_revocation import revoke_invitations_issuer_cannot_offer
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.security_journal.writer import KindClass, stage

logger = logging.getLogger(__name__)

#: `revoke_reason` de las sesiones y familias del nuevo Owner.
REVOKE_REASON_OWNER_TRANSFERRED = "owner_transferred"

_LOCK_USER_SQL = text("SELECT id, role, status, display_name FROM app_user WHERE id = :user_id FOR UPDATE")
_SET_ROLE_SQL = text(
    "UPDATE app_user SET role = :role, permissions_version = permissions_version + 1, "
    "updated_at = :now WHERE id = :user_id"
)
_READ_DIGEST_HEX_SQL = text("SELECT encode(subject_digest, 'hex') AS digest FROM app_user WHERE id = :user_id")
_REVOKE_SESSIONS_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason "
    "WHERE user_id = :user_id AND revoked_at IS NULL RETURNING id"
)
_REVOKE_REFRESH_TOKENS_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, revoke_reason = :reason "
    "WHERE status != 'revoked' AND session_id IN (SELECT id FROM session WHERE user_id = :user_id)"
)


@dataclass(frozen=True, slots=True)
class OwnerTransferred:
    pass


@dataclass(frozen=True, slots=True)
class NotOwner:
    """El actor ya no es un Owner activo con `owner.transfer`."""


@dataclass(frozen=True, slots=True)
class TargetNotFound:
    pass


@dataclass(frozen=True, slots=True)
class TargetIsSelf:
    pass


@dataclass(frozen=True, slots=True)
class TargetNotActiveAdmin:
    """El destino es Listener, está desactivado o ya es Owner: sólo un Admin activo puede recibir el rol."""


@dataclass(frozen=True, slots=True)
class JournalUnavailable:
    """B1: el traspaso es expansivo y el diario no está disponible; no se tocó nada."""


OwnerTransferResult = Union[
    OwnerTransferred, NotOwner, TargetNotFound, TargetIsSelf, TargetNotActiveAdmin, JournalUnavailable
]


class OwnerTransferService:
    """Una instancia por proceso `api`. Inyección del diario como en `UserDeletionService`."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        permission_store: PermissionStore,
        journal_preflight: Callable[[KindClass], Exception | None],
        journal_flush: Callable[[], Awaitable[object]],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._permission_store = permission_store
        self._journal_preflight = journal_preflight
        self._journal_flush = journal_flush
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def transfer(self, *, actor_id: UUID, session_id: UUID, target_id: UUID) -> OwnerTransferResult:
        if self._journal_failed():
            return JournalUnavailable()
        try:
            result = await self._transaction(actor_id=actor_id, session_id=session_id, target_id=target_id)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo traspasar el rol de Owner: la base de datos no respondió."
            ) from exc
        if isinstance(result, OwnerTransferred):
            await self._flush_journal()
        return result

    async def _transaction(self, *, actor_id: UUID, session_id: UUID, target_id: UUID) -> OwnerTransferResult:
        now = self._now()
        async with self._engine.connect() as connection:
            async with connection.begin():
                # N5: filas de `app_user` en orden de `id`.
                locked = {}
                for user_id in sorted({actor_id, target_id}):
                    locked[user_id] = (
                        await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})
                    ).mappings().first()
                actor_row, target_row = locked[actor_id], locked[target_id]

                denial = await self._denial(connection, actor_id, actor_row, target_id, target_row)
                if denial is not None:
                    return denial

                # El actor se carga antes de degradarlo: la auditoría de este traspaso y de las revocaciones
                # A3/A4 debe llevar el rol con el que actuó (`owner`), no el que tiene tras el UPDATE.
                actor = await load_audit_actor(connection, user_id=actor_id, session_id=session_id)

                # Degradar antes de promover: el índice único de Owner no admite dos filas ni un instante.
                await connection.execute(
                    _SET_ROLE_SQL, {"role": Role.ADMIN.value, "now": now, "user_id": actor_id}
                )
                await connection.execute(
                    _SET_ROLE_SQL, {"role": Role.OWNER.value, "now": now, "user_id": target_id}
                )

                revocation = {"now": now, "reason": REVOKE_REASON_OWNER_TRANSFERRED, "user_id": target_id}
                revoked = await connection.execute(_REVOKE_SESSIONS_SQL, revocation)
                revoked_ids = [row["id"] for row in revoked.mappings()]
                await connection.execute(_REVOKE_REFRESH_TOKENS_SQL, revocation)

                # A3: ni resets sobre ellos ni los que emitieron siguen siendo canjeables.
                await revoke_credential_resets_on_or_issued_by(connection, user_id=actor_id, actor=actor)
                await revoke_credential_resets_on_or_issued_by(connection, user_id=target_id, actor=actor)
                # A4: el saliente, ya Admin, pierde las invitaciones que sólo un Owner podía ofrecer.
                outgoing_permissions = (
                    await self._permission_store.load(actor_id, Role.ADMIN, connection=connection)
                ).permissions
                await revoke_invitations_issuer_cannot_offer(
                    connection,
                    issuer_id=actor_id,
                    issuer_status="active",
                    issuer_role=Role.ADMIN,
                    issuer_effective_permissions=outgoing_permissions,
                    actor=actor,
                    now=now,
                )

                # `record` y no `best_effort_audit`: un traspaso sin rastro no debe poder existir.
                await record(
                    connection,
                    AuditEntry(
                        action=AuditAction.OWNER_TRANSFER,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=actor,
                        target_user=AuditTargetUser(
                            user_id=target_id,
                            display_name=target_row["display_name"],
                            role=Role.OWNER,
                        ),
                        change_summary=ChangeSummary.role_changed(Role.ADMIN, Role.OWNER),
                    ),
                )
                # El digest se lee de la base y el payload lo lleva en hexadecimal (ADR-0039 §8).
                digest = (await connection.execute(_READ_DIGEST_HEX_SQL, {"user_id": target_id})).scalar_one()
                if digest is None:
                    raise ValueError("owner_transferred: el destino no tiene subject_digest")
                # Paso 7 de la spec: el diario va antes que los avisos, que sólo son entrega al confirmar.
                await stage(connection, "owner_transferred", {"to_digest": digest}, user_id=actor_id)
                await notify_permissions_changed(connection, actor_id)
                await notify_permissions_changed(connection, target_id)
                await notify_sessions_revoked(
                    connection, target_id, revoked_ids, REVOKE_REASON_OWNER_TRANSFERRED
                )
                return OwnerTransferred()

    async def _denial(
        self,
        connection: AsyncConnection,
        actor_id: UUID,
        actor_row: object,
        target_id: UUID,
        target_row: object,
    ) -> NotOwner | TargetNotFound | TargetIsSelf | TargetNotActiveAdmin | None:
        """Permiso y reglas de destino con las filas ya bloqueadas."""
        if (
            actor_row is None
            or actor_row["status"] != "active"  # type: ignore[index]
            or actor_row["role"] != Role.OWNER.value  # type: ignore[index]
        ):
            return NotOwner()
        try:
            effective = (
                await self._permission_store.load(actor_id, Role.OWNER, connection=connection)
            ).permissions
        except UnknownUserError:
            return NotOwner()
        if Permission.OWNER_TRANSFER not in effective:
            return NotOwner()
        if target_id == actor_id:
            return TargetIsSelf()
        if target_row is None:
            return TargetNotFound()
        if target_row["role"] != Role.ADMIN.value or target_row["status"] != "active":  # type: ignore[index]
            return TargetNotActiveAdmin()
        return None

    def _journal_failed(self) -> bool:
        try:
            return self._journal_preflight(KindClass.EXPANSIVE) is not None
        except Exception:  # noqa: BLE001 - la clase expansiva lo lanza; un llavero que no carga es un fallo del diario
            return True

    async def _flush_journal(self) -> None:
        try:
            await self._journal_flush()
        except Exception as exc:  # noqa: BLE001 - el traspaso ya está hecho; sólo la clase al log
            logger.error("admin.users.owner_transfer: vaciado del diario fallido error=%s", type(exc).__name__)
