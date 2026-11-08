"""Desactivar y reactivar la cuenta de otro usuario (M24a-2 S3, spec m24a-users §3.3, ADR-0039 §6-§8).

`POST /api/v1/admin/users/{id}/disable` y `/enable`. Toda la lógica vive aquí; la ruta sólo traduce HTTP.

Una transacción, en el orden de bloqueo N5:

1. `FOR UPDATE` de las filas `app_user` del actor y del objetivo **en orden de `id`** (dos administradores que
   se actúan mutuamente no se bloquean en cruz).
2. Con las filas frescas se vuelven a aplicar las reglas de objetivo y el permiso del actor: lo que dijo la
   ficha, o la sesión al validarse, puede haber cambiado desde entonces.
3. `status` y `permissions_version += 1`; si se desactiva, **todas** las sesiones y familias de refresh del objetivo.
4. Auditoría (`users.disable` / `users.enable`) y, lo último, `stage` del diario.
5. Commit y, ya fuera, `flush` del diario.

Clases B1: desactivar es restrictiva (el diario caído no la frena: la línea queda pendiente y se anota);
reactivar es expansiva (diario caído -> no se empieza, `JournalUnavailableForEnable`).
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
    SessionRevokeScope,
)
from melora.audit.store import record
from melora.identity.account_events_notify import (
    notify_account_disabled,
    notify_permissions_changed,
    notify_sessions_revoked,
)
from melora.identity.credential_reset_access_revocation import revoke_credential_resets_on_or_issued_by
from melora.identity.invitation_issuer_revocation import revoke_invitations_issuer_cannot_offer
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import (
    REASON_MISSING_PERMISSION,
    Permission,
    Role,
    UserRef,
    compute_user_actions,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.security_journal.writer import KindClass, stage

logger = logging.getLogger(__name__)

#: `revoke_reason` de las sesiones y familias que cierra una desactivación de cuenta.
REVOKE_REASON_ACCOUNT_DISABLED = "account_disabled"

_JOURNAL_PAYLOAD = {"via": "admin"}

_LOCK_USER_SQL = text("SELECT id, role, status, display_name FROM app_user WHERE id = :user_id FOR UPDATE")
_UPDATE_STATUS_SQL = text(
    "UPDATE app_user SET status = :status, permissions_version = permissions_version + 1, "
    "updated_at = :now WHERE id = :user_id"
)
_REVOKE_SESSIONS_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason "
    "WHERE user_id = :user_id AND revoked_at IS NULL RETURNING id"
)
# Todas las familias del usuario, no sólo las de las sesiones recién revocadas: una familia viva cuya
# sesión ya constaba revocada seguiría siendo una credencial válida.
_REVOKE_REFRESH_TOKENS_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, revoke_reason = :reason "
    "WHERE status != 'revoked' AND session_id IN (SELECT id FROM session WHERE user_id = :user_id)"
)


@dataclass(frozen=True, slots=True)
class StatusChanged:
    pass


@dataclass(frozen=True, slots=True)
class TargetNotVisible:
    """No existe, o el actor no podría verlo (`users.read`): ADR-0006 §2, no se distingue."""


@dataclass(frozen=True, slots=True)
class ActionDenied:
    """Una regla de objetivo o el permiso. `reason` es un código estable de `identity/permissions.py`."""

    reason: str


@dataclass(frozen=True, slots=True)
class JournalUnavailableForEnable:
    """B1: reactivar es expansiva y el diario no está disponible; no se tocó nada."""


UserStatusChangeResult = Union[
    StatusChanged, TargetNotVisible, ActionDenied, JournalUnavailableForEnable
]


class UserStatusService:
    """Una instancia por proceso `api`.

    `journal_preflight(klass)` devuelve el fallo del diario o `None`, o lo lanza (clase expansiva);
    `journal_flush` anexa las líneas pendientes. Se inyectan porque dependen del llavero y del
    directorio de la instancia, que sólo conoce `app.py`.
    """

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

    async def disable(
        self, *, actor_id: UUID, session_id: UUID, target_id: UUID
    ) -> UserStatusChangeResult:
        return await self._change(
            actor_id=actor_id, session_id=session_id, target_id=target_id, disable=True
        )

    async def enable(
        self, *, actor_id: UUID, session_id: UUID, target_id: UUID
    ) -> UserStatusChangeResult:
        return await self._change(
            actor_id=actor_id, session_id=session_id, target_id=target_id, disable=False
        )

    async def _change(
        self, *, actor_id: UUID, session_id: UUID, target_id: UUID, disable: bool
    ) -> UserStatusChangeResult:
        klass = KindClass.RESTRICTIVE if disable else KindClass.EXPANSIVE
        journal_failure = self._preflight(klass)
        if journal_failure is not None and not disable:
            return JournalUnavailableForEnable()

        try:
            result = await self._transaction(
                actor_id=actor_id, session_id=session_id, target_id=target_id, disable=disable
            )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo cambiar el estado de la cuenta: la base de datos no respondió."
            ) from exc
        if not isinstance(result, StatusChanged):
            return result

        if journal_failure is not None:
            logger.warning(
                "admin.users.disable: diario no disponible, la linea queda pendiente error=%s",
                type(journal_failure).__name__,
            )
        await self._flush_journal()
        return result

    async def _transaction(
        self, *, actor_id: UUID, session_id: UUID, target_id: UUID, disable: bool
    ) -> UserStatusChangeResult:
        now = self._now()
        async with self._engine.connect() as connection:
            async with connection.begin():
                # N5: filas de `app_user` en orden de `id`.
                locked = {}
                for user_id in sorted({actor_id, target_id}):
                    row = (
                        await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})
                    ).mappings().first()
                    locked[user_id] = row
                actor_row, target_row = locked[actor_id], locked[target_id]

                denial = await self._denial(
                    connection, actor_id, actor_row, target_id, target_row, disable
                )
                if denial is not None:
                    return denial

                await connection.execute(
                    _UPDATE_STATUS_SQL,
                    {
                        "status": "disabled" if disable else "active",
                        "now": now,
                        "user_id": target_id,
                    },
                )
                revoked_ids: list[UUID] = []
                if disable:
                    revocation = {
                        "now": now,
                        "reason": REVOKE_REASON_ACCOUNT_DISABLED,
                        "user_id": target_id,
                    }
                    revoked = await connection.execute(_REVOKE_SESSIONS_SQL, revocation)
                    revoked_ids = [row["id"] for row in revoked.mappings()]
                    await connection.execute(_REVOKE_REFRESH_TOKENS_SQL, revocation)

                actor = await load_audit_actor(
                    connection, user_id=actor_id, session_id=session_id
                )
                if disable:
                    # A4: un desactivado ya no sostiene invitaciones (no hace falta cargar permisos).
                    await revoke_invitations_issuer_cannot_offer(
                        connection,
                        issuer_id=target_id,
                        issuer_status="disabled",
                        issuer_role=Role(target_row["role"]),
                        issuer_effective_permissions=frozenset(),
                        actor=actor,
                        now=now,
                    )
                    # A3: ni resets sobre él ni los que emitió siguen siendo canjeables.
                    await revoke_credential_resets_on_or_issued_by(
                        connection, user_id=target_id, actor=actor, now=now
                    )
                # `record` y no `best_effort_audit`: una desactivación sin rastro no debe poder existir.
                await record(
                    connection,
                    AuditEntry(
                        action=AuditAction.USERS_DISABLE if disable else AuditAction.USERS_ENABLE,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=actor,
                        target_user=AuditTargetUser(
                            user_id=target_id,
                            display_name=target_row["display_name"],
                            role=Role(target_row["role"]),
                        ),
                        change_summary=(
                            ChangeSummary.sessions_revoked(SessionRevokeScope.ALL, len(revoked_ids))
                            if disable
                            else ChangeSummary.empty()
                        ),
                    ),
                )
                # Los avisos (ADR-0039 §7) van dentro de la transacción: se entregan sólo al confirmar.
                # Desactivar avisa del estado y de cada sesión cerrada; reactivar sube la versión de permisos.
                if disable:
                    await notify_account_disabled(connection, target_id)
                    await notify_sessions_revoked(
                        connection, target_id, revoked_ids, REVOKE_REASON_ACCOUNT_DISABLED
                    )
                else:
                    await notify_permissions_changed(connection, target_id)
                # Lo último que bloquea la transacción (N5).
                await stage(
                    connection,
                    "user_disabled" if disable else "user_enabled",
                    _JOURNAL_PAYLOAD,
                    user_id=target_id,
                )
                return StatusChanged()

    async def _denial(
        self,
        connection: AsyncConnection,
        actor_id: UUID,
        actor_row: object,
        target_id: UUID,
        target_row: object,
        disable: bool,
    ) -> TargetNotVisible | ActionDenied | None:
        """Las reglas de objetivo y el permiso, con las filas ya bloqueadas."""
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

        actions = compute_user_actions(
            UserRef(id=actor_id, role=actor_role),
            effective,
            UserRef(id=target_id, role=Role(target_row["role"])),  # type: ignore[index]
            target_disabled=target_row["status"] == "disabled",  # type: ignore[index]
        )
        decision = actions["disable" if disable else "enable"]
        if not decision.allowed:
            assert decision.reason is not None  # toda denegación lleva motivo
            return ActionDenied(decision.reason)
        return None

    def _preflight(self, klass: KindClass) -> Exception | None:
        try:
            return self._journal_preflight(klass)
        except Exception as exc:  # noqa: BLE001 - expansiva lo lanza; un llavero que no carga es un fallo del diario
            return exc

    async def _flush_journal(self) -> None:
        try:
            await self._journal_flush()
        except Exception as exc:  # noqa: BLE001 - el cambio ya esta hecho; solo la clase al log
            logger.error("admin.users.status: vaciado del diario fallido error=%s", type(exc).__name__)
