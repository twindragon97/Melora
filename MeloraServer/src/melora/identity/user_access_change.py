"""Cambiar el rol de otra cuenta y editar sus permisos retirados (M24a-2 S4, spec m24a-users §3.3, ADR-0039 §8).

`PUT /api/v1/admin/users/{id}/role` y `/permissions`. Toda la lógica vive aquí; la ruta sólo traduce HTTP.

Una transacción por operación, en el orden de bloqueo N5:

1. `FOR UPDATE` de las filas `app_user` del actor y del objetivo **en orden de `id`**.
2. Con las filas frescas se vuelven a aplicar las reglas de objetivo y los permisos del actor.
3. Cambio, `permissions_version += 1`, auditoría (`users.role.change` / `users.permissions.change`) y, lo último,
   `stage` del diario. Commit y, ya fuera, `flush`.

Los permisos se guardan como **excepciones sobre el paquete del rol** (`user_permission_grant`, 0005): retirar es una
fila `granted = false`; devolver es borrarla, y el usuario vuelve al paquete de su rol. Aquí nunca se escribe
`granted = true`. Cambiar de rol no toca las filas: una retirada de `downloads.request` sigue vigente tras ascender.
Cambiar de rol tampoco revoca sesiones (sólo desactivar lo hace): el `permissions_version` y el evento de S5 bastan.

Clases B1: ascender (a `admin`) y devolver un permiso son expansivas (diario caído -> no se empieza, nada se
escribe); degradar y retirar son restrictivas. Una edición que mezcla retirar y devolver es expansiva. La clase de
la edición de permisos depende de la diferencia con lo guardado, así que el preflight corre dentro de la
transacción, tras las reglas y antes de escribir.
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
from melora.identity.account_events_notify import notify_permissions_changed
from melora.identity.credential_reset_access_revocation import (
    revoke_credential_resets_issued_without_authority,
    revoke_credential_resets_on_or_issued_by,
)
from melora.identity.invitation_issuer_revocation import revoke_invitations_issuer_cannot_offer
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import (
    REASON_MISSING_PERMISSION,
    Permission,
    Role,
    UserAction,
    UserRef,
    can_act_on,
    check_permission_changes,
)
from melora.identity.user_status_change import ActionDenied, TargetNotVisible
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.security_journal.writer import KindClass, stage

logger = logging.getLogger(__name__)

_LOCK_USER_SQL = text("SELECT id, role, status, display_name FROM app_user WHERE id = :user_id FOR UPDATE")
_UPDATE_ROLE_SQL = text(
    "UPDATE app_user SET role = :role, permissions_version = permissions_version + 1, "
    "updated_at = :now WHERE id = :user_id"
)
_BUMP_VERSION_SQL = text(
    "UPDATE app_user SET permissions_version = permissions_version + 1, updated_at = :now WHERE id = :user_id"
)
_SELECT_REVOKED_SQL = text(
    "SELECT permission FROM user_permission_grant WHERE user_id = :user_id AND granted = false"
)
# Sin `ON CONFLICT DO UPDATE`: la 0060 sólo concede INSERT y DELETE. Retirar = borrar la fila previa y poner la
# retirada; devolver = borrar. Seguro porque la fila del objetivo está bloqueada. El INSERT no nombra `granted`:
# la 0061 sólo concede INSERT sobre (user_id, permission, created_at) y la columna vale false por defecto.
_DELETE_GRANT_SQL = text(
    "DELETE FROM user_permission_grant WHERE user_id = :user_id AND permission = :permission"
)
_INSERT_REVOCATION_SQL = text(
    "INSERT INTO user_permission_grant (user_id, permission, created_at) "
    "VALUES (:user_id, :permission, :now)"
)


@dataclass(frozen=True, slots=True)
class AccessChanged:
    """`changed` es falso si lo pedido ya estaba así: no se escribió nada ni se tocó el diario."""

    changed: bool
    journal_failure: Exception | None = None


@dataclass(frozen=True, slots=True)
class JournalUnavailableForExpansion:
    """B1: la operación es expansiva y el diario no está disponible; no se escribió nada."""


UserAccessChangeResult = Union[
    AccessChanged, TargetNotVisible, ActionDenied, JournalUnavailableForExpansion
]


class UserAccessService:
    """Una instancia por proceso `api`. Los dos callables del diario los inyecta `app.py` (ver `UserStatusService`)."""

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

    async def change_role(
        self, *, actor_id: UUID, session_id: UUID, target_id: UUID, new_role: Role
    ) -> UserAccessChangeResult:
        async def work(connection: AsyncConnection, now: datetime) -> UserAccessChangeResult:
            return await self._change_role(connection, now, actor_id, session_id, target_id, new_role)

        return await self._run(work, "el rol")

    async def change_permissions(
        self,
        *,
        actor_id: UUID,
        session_id: UUID,
        target_id: UUID,
        revoked: frozenset[Permission],
    ) -> UserAccessChangeResult:
        """`revoked` es el conjunto **completo** que debe quedar retirado, no un incremento."""

        async def work(connection: AsyncConnection, now: datetime) -> UserAccessChangeResult:
            return await self._change_permissions(
                connection, now, actor_id, session_id, target_id, revoked
            )

        return await self._run(work, "los permisos")

    async def _run(
        self,
        work: Callable[[AsyncConnection, datetime], Awaitable[UserAccessChangeResult]],
        what: str,
    ) -> UserAccessChangeResult:
        now = self._now()
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    result = await work(connection, now)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                f"No se pudo cambiar {what} de la cuenta: la base de datos no respondió."
            ) from exc
        if not isinstance(result, AccessChanged) or not result.changed:
            return result

        if result.journal_failure is not None:
            logger.warning(
                "admin.users.access: diario no disponible, la linea queda pendiente error=%s",
                type(result.journal_failure).__name__,
            )
        try:
            await self._journal_flush()
        except Exception as exc:  # noqa: BLE001 - el cambio ya esta hecho; solo la clase al log
            logger.error("admin.users.access: vaciado del diario fallido error=%s", type(exc).__name__)
        return result

    async def _change_role(
        self,
        connection: AsyncConnection,
        now: datetime,
        actor_id: UUID,
        session_id: UUID,
        target_id: UUID,
        new_role: Role,
    ) -> UserAccessChangeResult:
        actor_row, target_row = await self._lock_rows(connection, actor_id, target_id)
        authorized = await self._authorize(
            connection, actor_id, actor_row, target_id, target_row, UserAction.ASSIGN_ROLE, new_role
        )
        if not isinstance(authorized, frozenset):
            return authorized

        before = Role(target_row["role"])
        if before is new_role:
            return AccessChanged(changed=False)

        klass = KindClass.EXPANSIVE if new_role is Role.ADMIN else KindClass.RESTRICTIVE
        journal_failure = self._preflight(klass)
        if journal_failure is not None and klass is KindClass.EXPANSIVE:
            return JournalUnavailableForExpansion()

        await connection.execute(
            _UPDATE_ROLE_SQL, {"role": new_role.value, "now": now, "user_id": target_id}
        )
        await self._revoke_lost_invitations(
            connection, now, actor_id, session_id, target_id, target_row, new_role, role_changed=True
        )
        await self._audit(
            connection,
            actor_id,
            session_id,
            target_id,
            target_row,
            AuditAction.USERS_ROLE_CHANGE,
            ChangeSummary.role_changed(before, new_role),
        )
        # Aviso dentro de la transacción (ADR-0039 §7); lo último que bloquea sigue siendo el `stage` (N5).
        await notify_permissions_changed(connection, target_id)
        await stage(
            connection,
            "role_changed",
            {"from": before.value, "to": new_role.value},
            user_id=target_id,
        )
        return AccessChanged(changed=True, journal_failure=journal_failure)

    async def _change_permissions(
        self,
        connection: AsyncConnection,
        now: datetime,
        actor_id: UUID,
        session_id: UUID,
        target_id: UUID,
        revoked: frozenset[Permission],
    ) -> UserAccessChangeResult:
        actor_row, target_row = await self._lock_rows(connection, actor_id, target_id)
        authorized = await self._authorize(
            connection, actor_id, actor_row, target_id, target_row, UserAction.EDIT_PERMISSIONS, None
        )
        if not isinstance(authorized, frozenset):
            return authorized

        stored = await connection.execute(_SELECT_REVOKED_SQL, {"user_id": target_id})
        current = frozenset(Permission(row["permission"]) for row in stored.mappings())
        to_revoke = revoked - current
        to_restore = current - revoked
        if not to_revoke and not to_restore:
            return AccessChanged(changed=False)

        decision = check_permission_changes(authorized, to_revoke | to_restore)
        if not decision.allowed:
            assert decision.reason is not None  # toda denegación lleva motivo
            return ActionDenied(decision.reason)

        klass = KindClass.EXPANSIVE if to_restore else KindClass.RESTRICTIVE
        journal_failure = self._preflight(klass)
        if journal_failure is not None and klass is KindClass.EXPANSIVE:
            return JournalUnavailableForExpansion()

        for permission in sorted(to_restore | to_revoke):
            await connection.execute(
                _DELETE_GRANT_SQL, {"user_id": target_id, "permission": permission.value}
            )
        for permission in sorted(to_revoke):
            await connection.execute(
                _INSERT_REVOCATION_SQL,
                {"user_id": target_id, "permission": permission.value, "now": now},
            )
        await connection.execute(_BUMP_VERSION_SQL, {"now": now, "user_id": target_id})
        await self._revoke_lost_invitations(
            connection,
            now,
            actor_id,
            session_id,
            target_id,
            target_row,
            Role(target_row["role"]),  # type: ignore[index]
            role_changed=False,
        )
        await self._audit(
            connection,
            actor_id,
            session_id,
            target_id,
            target_row,
            AuditAction.USERS_PERMISSIONS_CHANGE,
            ChangeSummary.permissions_changed(len(to_revoke), len(to_restore)),
        )
        await notify_permissions_changed(connection, target_id)
        await stage(
            connection,
            "permissions_changed",
            {
                "revoked": sorted(p.value for p in to_revoke),
                "restored": sorted(p.value for p in to_restore),
            },
            user_id=target_id,
        )
        return AccessChanged(changed=True, journal_failure=journal_failure)

    async def _lock_rows(
        self, connection: AsyncConnection, actor_id: UUID, target_id: UUID
    ) -> tuple[object, object]:
        # N5: filas de `app_user` en orden de `id`.
        locked = {}
        for user_id in sorted({actor_id, target_id}):
            result = await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})
            locked[user_id] = result.mappings().first()
        return locked[actor_id], locked[target_id]

    async def _authorize(
        self,
        connection: AsyncConnection,
        actor_id: UUID,
        actor_row: object,
        target_id: UUID,
        target_row: object,
        action: UserAction,
        new_role: Role | None,
    ) -> TargetNotVisible | ActionDenied | frozenset[Permission]:
        """Las reglas de objetivo y el permiso, con las filas ya bloqueadas. Devuelve los permisos del actor."""
        # Con la fila bloqueada se ve el estado confirmado: si otro Owner desactivó al actor entre la
        # validación de su sesión y este bloqueo, ya no puede actuar.
        if actor_row is None or actor_row["status"] != "active":  # type: ignore[index]
            return ActionDenied(REASON_MISSING_PERMISSION)
        if target_row is None:
            return TargetNotVisible()
        actor_role = Role(actor_row["role"])  # type: ignore[index]
        try:
            effective = (
                await self._permission_store.load(actor_id, actor_role, connection=connection)
            ).permissions
        except UnknownUserError:
            return ActionDenied(REASON_MISSING_PERMISSION)
        if Permission.USERS_READ not in effective:
            return TargetNotVisible()

        decision = can_act_on(
            UserRef(id=actor_id, role=actor_role),
            UserRef(id=target_id, role=Role(target_row["role"])),  # type: ignore[index]
            action,
            new_role=new_role,
            target_disabled=target_row["status"] == "disabled",  # type: ignore[index]
        )
        if not decision.allowed:
            assert decision.reason is not None  # toda denegación lleva motivo
            return ActionDenied(decision.reason)

        required = (
            Permission.USERS_ROLES_ASSIGN
            if action is UserAction.ASSIGN_ROLE
            else Permission.USERS_MANAGE
        )
        if required not in effective:
            return ActionDenied(REASON_MISSING_PERMISSION)
        if new_role is Role.ADMIN and Permission.USERS_ROLES_ASSIGN_ADMIN not in effective:
            return ActionDenied(REASON_MISSING_PERMISSION)
        return effective

    async def _audit(
        self,
        connection: AsyncConnection,
        actor_id: UUID,
        session_id: UUID,
        target_id: UUID,
        target_row: object,
        action: AuditAction,
        summary: ChangeSummary,
    ) -> None:
        actor = await load_audit_actor(connection, user_id=actor_id, session_id=session_id)
        # `record` y no `best_effort_audit`: un cambio de acceso sin rastro no debe poder existir.
        await record(
            connection,
            AuditEntry(
                action=action,
                outcome=AuditOutcome.SUCCEEDED,
                actor=actor,
                target_user=AuditTargetUser(
                    user_id=target_id,
                    display_name=target_row["display_name"],  # type: ignore[index]
                    role=Role(target_row["role"]),  # type: ignore[index]
                ),
                change_summary=summary,
            ),
        )

    async def _revoke_lost_invitations(
        self,
        connection: AsyncConnection,
        now: datetime,
        actor_id: UUID,
        session_id: UUID,
        target_id: UUID,
        target_row: object,
        new_role: Role,
        *,
        role_changed: bool,
    ) -> None:
        """A4 y A3: con el cambio ya escrito, el objetivo pierde las invitaciones que ya no podría emitir y los
        resets que su nuevo acceso invalida (un cambio de rol, todos los suyos; de permisos, los que emitió sin
        `users.manage`)."""
        effective = (
            await self._permission_store.load(target_id, new_role, connection=connection)
        ).permissions
        actor = await load_audit_actor(connection, user_id=actor_id, session_id=session_id)
        await revoke_invitations_issuer_cannot_offer(
            connection,
            issuer_id=target_id,
            issuer_status=target_row["status"],  # type: ignore[index]
            issuer_role=new_role,
            issuer_effective_permissions=effective,
            actor=actor,
            now=now,
        )
        if role_changed:
            await revoke_credential_resets_on_or_issued_by(connection, user_id=target_id, actor=actor, now=now)
        else:
            await revoke_credential_resets_issued_without_authority(
                connection,
                issuer_id=target_id,
                issuer_effective_permissions=effective,
                actor=actor,
                now=now,
            )

    def _preflight(self, klass: KindClass) -> Exception | None:
        try:
            return self._journal_preflight(klass)
        except Exception as exc:  # noqa: BLE001 - expansiva lo lanza; un llavero que no carga es un fallo del diario
            return exc
