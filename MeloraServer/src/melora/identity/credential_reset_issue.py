"""Emitir el reset de credencial de otro usuario (M24a-4 S1b, spec m24a-users §5.3, ADR-0039 §3).

`POST /api/v1/admin/users/{id}/credential-reset`. La ruta sólo traduce HTTP; aquí está la lógica:

1. Base del enlace (`MELORA_PUBLIC_URL` gana; si no, la del cliente validada).
2. Diario: emitir es expansiva (concede una vía de entrada a la cuenta), así que con el diario caído no se empieza.
3. Una transacción, en el orden de bloqueo N5: `FOR UPDATE` de las filas `app_user` del emisor y del objetivo
   en orden de `id`; con las filas frescas se reevalúan las reglas de objetivo y el permiso; se revoca el token
   vivo anterior (el índice único parcial sólo admite uno por usuario, también si ya caducó) y se inserta el nuevo;
   auditoría.

Las sesiones del objetivo NO se tocan aquí: se cierran al canjear (D-331.1).
El código en claro sólo existe en la respuesta: ni la auditoría ni los registros lo reciben, ni su hash.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Union
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditTargetUser,
    ChangeSummary,
)
from melora.audit.store import record
from melora.identity.invitation_create import BaseUrlInvalid
from melora.identity.link_base import InvalidLinkBase, link_base
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import (
    REASON_MISSING_PERMISSION,
    REASON_TARGET_IS_OWNER,
    Permission,
    Role,
    UserAction,
    UserRef,
    can_act_on,
)
from melora.identity.redeem_code import code_hash, format_code, generate_code
from melora.identity.user_status_change import ActionDenied, TargetNotVisible
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.security_journal.writer import KindClass

_LOCK_USER_SQL = text("SELECT id, role, status, display_name FROM app_user WHERE id = :user_id FOR UPDATE")
# Antes del INSERT y también para un token ya caducado: el índice único parcial cuenta todo lo no usado ni revocado.
_REVOKE_PREVIOUS_SQL = text(
    "UPDATE credential_reset SET revoked_at = now() "
    "WHERE user_id = :user_id AND revoked_at IS NULL AND used_at IS NULL"
)
# Un solo reloj, el de la base (el mismo que usan el canje y la revocación): `now()` es el de la transacción, así
# que `created_at` y `expires_at` son coherentes entre sí.
_INSERT_RESET_SQL = text(
    "INSERT INTO credential_reset (id, user_id, token_hash, created_by_user_id, created_at, expires_at, "
    "link_base_url) "
    "VALUES (:id, :user_id, :token_hash, :created_by_user_id, now(), now() + make_interval(hours => :ttl_hours), "
    ":link_base_url) RETURNING expires_at"
)


@dataclass(frozen=True, slots=True)
class CredentialResetIssued:
    id: UUID
    code: str
    link: str
    expires_at: datetime
    link_uses_public_url: bool


@dataclass(frozen=True, slots=True)
class JournalUnavailableForReset:
    """B1: emitir es expansiva y el diario no está disponible; no se tocó nada."""


CredentialResetIssueResult = Union[
    CredentialResetIssued,
    TargetNotVisible,
    ActionDenied,
    BaseUrlInvalid,
    JournalUnavailableForReset,
]


class CredentialResetIssueService:
    """Una instancia por proceso `api`. `public_url` es `load_public_url` (se lee en cada llamada)."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        permission_store: PermissionStore,
        journal_preflight: Callable[[KindClass], Exception | None],
        public_url: Callable[[], str | None],
        ttl_hours: int,
    ) -> None:
        self._engine = engine
        self._permission_store = permission_store
        self._journal_preflight = journal_preflight
        self._public_url = public_url
        self._ttl_hours = ttl_hours

    async def issue(
        self, *, actor_id: UUID, session_id: UUID, target_id: UUID, client_base_url: str
    ) -> CredentialResetIssueResult:
        public_url = self._public_url()
        try:
            base = link_base(public_url, client_base_url)
        except InvalidLinkBase:
            return BaseUrlInvalid()

        try:
            journal_failure = self._journal_preflight(KindClass.EXPANSIVE)
        except Exception:  # noqa: BLE001 - la clase expansiva lo lanza; cualquier fallo del diario cuenta igual
            return JournalUnavailableForReset()
        if journal_failure is not None:
            return JournalUnavailableForReset()

        normalized = generate_code()
        reset_id = uuid4()
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    # N5: filas de `app_user` en orden de `id`.
                    locked = {}
                    for user_id in sorted({actor_id, target_id}):
                        locked[user_id] = (
                            await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})
                        ).mappings().first()
                    actor_row, target_row = locked[actor_id], locked[target_id]

                    # Con la fila bloqueada se ve el estado confirmado, no el de la validación de la sesión.
                    if actor_row is None or actor_row["status"] != "active":
                        return ActionDenied(REASON_MISSING_PERMISSION)
                    if target_row is None:
                        return TargetNotVisible()
                    actor_role = Role(actor_row["role"])
                    try:
                        effective = (
                            await self._permission_store.load(actor_id, actor_role, connection=connection)
                        ).permissions
                    except UnknownUserError:
                        return ActionDenied(REASON_MISSING_PERMISSION)
                    if Permission.USERS_READ not in effective:
                        return TargetNotVisible()

                    target_role = Role(target_row["role"])
                    decision = can_act_on(
                        UserRef(id=actor_id, role=actor_role),
                        UserRef(id=target_id, role=target_role),
                        UserAction.RESET_PASSWORD,
                        target_disabled=target_row["status"] == "disabled",
                    )
                    if not decision.allowed:
                        assert decision.reason is not None  # toda denegación lleva motivo
                        return ActionDenied(decision.reason)
                    # Nadie emite sobre el Owner por la API (break-glass por consola, D-328.5), tampoco el Owner.
                    if target_role is Role.OWNER:
                        return ActionDenied(REASON_TARGET_IS_OWNER)
                    if Permission.USERS_MANAGE not in effective:
                        return ActionDenied(REASON_MISSING_PERMISSION)

                    await connection.execute(_REVOKE_PREVIOUS_SQL, {"user_id": target_id})
                    expires_at = (
                        await connection.execute(
                            _INSERT_RESET_SQL,
                            {
                                "id": reset_id,
                                "user_id": target_id,
                                "token_hash": code_hash(normalized),
                                "created_by_user_id": actor_id,
                                "ttl_hours": self._ttl_hours,
                                "link_base_url": base,
                            },
                        )
                    ).scalar_one()
                    actor = await load_audit_actor(connection, user_id=actor_id, session_id=session_id)
                    # `record` y no `best_effort_audit`: un reset sin rastro no debe poder existir.
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.USERS_CREDENTIAL_RESET_ISSUED,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=actor,
                            target_user=AuditTargetUser(
                                user_id=target_id,
                                display_name=target_row["display_name"],
                                role=target_role,
                            ),
                            change_summary=ChangeSummary.empty(),
                        ),
                    )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo emitir el reset de credencial: la base de datos no respondió."
            ) from exc

        code = format_code(normalized)
        return CredentialResetIssued(
            id=reset_id,
            code=code,
            link=f"{base}/reset#{code}",
            expires_at=expires_at,
            link_uses_public_url=bool(public_url),
        )
