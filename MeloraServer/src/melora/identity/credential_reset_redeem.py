"""Canjear el reset de credencial en dos fases (M24a-4 S2, spec m24a-users §5.3, ADR-0039 §3).

`POST /api/v1/auth/credential-reset/redeem`, pública. Cualquier fallo es el mismo `ResetInvalid`:

1. **Sin bloqueo ni transacción larga:** el código normalizado se busca por hash (canjeable ahora) y se valida la
   política de la contraseña nueva. Si algo falla, nada de Argon2. Después se calcula el hash nuevo.
2. **Una transacción**, en el orden de bloqueo N5: `FOR UPDATE` de las filas `app_user` del objetivo y del emisor
   en orden de `id`, luego la fila del token, y el diario al final. Con todo bloqueado se revalida lo que la
   emisión daba por bueno (A3): el token sigue vivo, el emisor sigue activo y con `users.manage`, el objetivo sigue
   activo, no es Owner y `can_act_on` lo permite con los roles de ahora. Si vale: se consume el token, se guarda el
   hash, se cierran **todas** las sesiones del objetivo con sus familias de refresh y se audita.

No crea sesión: el objetivo no tiene ninguna en esta petición. Nunca se registra el código, su hash ni la
contraseña; un error de SQLAlchemy lleva los parámetros de la sentencia, así que el llamante recibe
`DatabaseUnavailableError` con mensaje fijo.

`credential_changed` es restrictiva (B1): si el diario no está disponible antes de empezar, se anota y se sigue;
si `stage` falla dentro de la transacción, ésta se deshace y la ruta responde 503.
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
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditTargetUser,
    ChangeSummary,
)
from melora.audit.store import record
from melora.identity.account_events_notify import notify_sessions_revoked
from melora.identity.passwords import Argon2PasswordHasher, validate_password_policy
from melora.identity.password_change import REVOKE_REASON_PASSWORD_CHANGED
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role, UserAction, UserRef, can_act_on
from melora.identity.redeem_code import code_hash, normalize_code
from melora.platform.errors import DatabaseUnavailableError, WeakPasswordError
from melora.platform.security_journal.writer import stage

logger = logging.getLogger(__name__)

_JOURNAL_KIND = "credential_changed"
_JOURNAL_PAYLOAD = {"via": "admin_reset"}
_ACTIVE = "active"

_SELECT_REDEEMABLE_SQL = text(
    "SELECT id, user_id, created_by_user_id FROM credential_reset "
    "WHERE token_hash = :token_hash AND revoked_at IS NULL AND used_at IS NULL AND expires_at > now()"
)
_LOCK_USER_SQL = text("SELECT id, role, status, display_name FROM app_user WHERE id = :user_id FOR UPDATE")
_LOCK_RESET_SQL = text(
    "SELECT user_id, created_by_user_id, revoked_at, used_at, expires_at > now() AS live "
    "FROM credential_reset WHERE id = :reset_id FOR UPDATE"
)
_CONSUME_RESET_SQL = text(
    "UPDATE credential_reset SET used_at = :now "
    "WHERE id = :reset_id AND used_at IS NULL AND revoked_at IS NULL RETURNING id"
)
_UPDATE_PASSWORD_SQL = text(
    "UPDATE app_user SET password_hash = :password_hash, updated_at = :now WHERE id = :user_id"
)
# Todas las sesiones: el objetivo no tiene ninguna en esta petición que excluir.
_REVOKE_SESSIONS_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason "
    "WHERE user_id = :user_id AND revoked_at IS NULL RETURNING id"
)
_REVOKE_REFRESH_TOKENS_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, revoke_reason = :reason "
    "WHERE status != 'revoked' AND session_id IN (SELECT id FROM session WHERE user_id = :user_id)"
)


@dataclass(frozen=True, slots=True)
class CredentialResetRedeemed:
    pass


@dataclass(frozen=True, slots=True)
class ResetInvalid:
    """Código basura, inexistente, usado, revocado, caducado, contraseña débil o autoridad perdida."""


CredentialResetRedeemResult = Union[CredentialResetRedeemed, ResetInvalid]


class _RollBack(Exception):
    """Sólo deshace la transacción con un resultado ya decidido."""


class CredentialResetRedeemService:
    """Una instancia por proceso `api`; comparte el `Argon2PasswordHasher` del login."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        permission_store: PermissionStore,
        hasher: Argon2PasswordHasher,
        instance_name: str,
        journal_preflight: Callable[[], Exception | None],
        journal_flush: Callable[[], Awaitable[object]],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._permission_store = permission_store
        self._hasher = hasher
        self._instance_name = instance_name
        self._journal_preflight = journal_preflight
        self._journal_flush = journal_flush
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def redeem(self, *, raw_code: str, new_password: str) -> CredentialResetRedeemResult:
        normalized = normalize_code(raw_code)
        if normalized is None:
            return ResetInvalid()
        try:
            async with self._engine.connect() as connection:
                reset = (
                    (await connection.execute(_SELECT_REDEEMABLE_SQL, {"token_hash": code_hash(normalized)}))
                    .mappings()
                    .first()
                )
            if reset is None:
                return ResetInvalid()
            try:
                validate_password_policy(new_password, instance_name=self._instance_name)
            except WeakPasswordError:
                return ResetInvalid()

            new_hash = await self._hasher.hash(new_password)
            journal_failure = self._preflight()
            result = await self._redeem(
                reset_id=reset["id"],
                target_id=reset["user_id"],
                issuer_id=reset["created_by_user_id"],
                new_hash=new_hash,
            )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo canjear el reset de credencial: la base de datos no respondió."
            ) from exc

        if isinstance(result, CredentialResetRedeemed):
            if journal_failure is not None:
                logger.warning(
                    "auth.credential_reset: diario no disponible, la linea queda pendiente error=%s",
                    type(journal_failure).__name__,
                )
            await self._flush_journal()
        return result

    async def _redeem(
        self, *, reset_id: UUID, target_id: UUID, issuer_id: UUID, new_hash: str
    ) -> CredentialResetRedeemResult:
        now = self._now()
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    # N5: filas de `app_user` en orden de `id`, y después el token.
                    locked = {}
                    for user_id in sorted({target_id, issuer_id}):
                        locked[user_id] = (
                            await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})
                        ).mappings().first()
                    target, issuer = locked[target_id], locked[issuer_id]
                    token = (
                        (await connection.execute(_LOCK_RESET_SQL, {"reset_id": reset_id}))
                        .mappings()
                        .first()
                    )
                    if (
                        token is None
                        or token["revoked_at"] is not None
                        or token["used_at"] is not None
                        or not token["live"]
                        or token["user_id"] != target_id
                        or token["created_by_user_id"] != issuer_id
                        or target is None
                        or issuer is None
                        or target["status"] != _ACTIVE
                        or issuer["status"] != _ACTIVE
                    ):
                        raise _RollBack
                    issuer_role = Role(issuer["role"])
                    target_role = Role(target["role"])
                    if target_role is Role.OWNER:
                        raise _RollBack
                    try:
                        effective = (
                            await self._permission_store.load(issuer_id, issuer_role, connection=connection)
                        ).permissions
                    except UnknownUserError:
                        raise _RollBack from None
                    if Permission.USERS_MANAGE not in effective:
                        raise _RollBack
                    decision = can_act_on(
                        UserRef(id=issuer_id, role=issuer_role),
                        UserRef(id=target_id, role=target_role),
                        UserAction.RESET_PASSWORD,
                        target_disabled=False,
                    )
                    if not decision.allowed:
                        raise _RollBack

                    consumed = await connection.execute(_CONSUME_RESET_SQL, {"reset_id": reset_id, "now": now})
                    if consumed.mappings().first() is None:
                        raise _RollBack
                    await connection.execute(
                        _UPDATE_PASSWORD_SQL, {"password_hash": new_hash, "now": now, "user_id": target_id}
                    )
                    revocation = {"now": now, "reason": REVOKE_REASON_PASSWORD_CHANGED, "user_id": target_id}
                    revoked = await connection.execute(_REVOKE_SESSIONS_SQL, revocation)
                    revoked_ids = [row["id"] for row in revoked.mappings()]
                    await connection.execute(_REVOKE_REFRESH_TOKENS_SQL, revocation)
                    await notify_sessions_revoked(
                        connection, target_id, revoked_ids, REVOKE_REASON_PASSWORD_CHANGED
                    )
                    # `record` y no `best_effort_audit`: un cambio de credencial sin rastro no debe poder existir.
                    # El actor es el objetivo (quien cambia su credencial); el emisor consta en la auditoría de
                    # la emisión, que enlaza por usuario.
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.USERS_CREDENTIAL_RESET_REDEEMED,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=AuditActor.user(
                                user_id=target_id, display_name=target["display_name"], role=target_role
                            ),
                            target_user=AuditTargetUser(
                                user_id=target_id, display_name=target["display_name"], role=target_role
                            ),
                            change_summary=ChangeSummary.empty(),
                        ),
                    )
                    # Lo último que bloquea la transacción (N5).
                    await stage(connection, _JOURNAL_KIND, _JOURNAL_PAYLOAD, user_id=target_id)
        except _RollBack:
            return ResetInvalid()
        return CredentialResetRedeemed()

    def _preflight(self) -> Exception | None:
        try:
            return self._journal_preflight()
        except Exception as exc:  # noqa: BLE001 - un llavero que no carga es un fallo del diario
            return exc

    async def _flush_journal(self) -> None:
        try:
            await self._journal_flush()
        except Exception as exc:  # noqa: BLE001 - la contraseña ya cambio; solo la clase al log
            logger.error("auth.credential_reset: vaciado del diario fallido error=%s", type(exc).__name__)
