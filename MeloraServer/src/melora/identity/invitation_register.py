"""Registro por invitación, servicio sin HTTP (M24a-3 S5a, spec m24a-users §4.3, ADR-0039 §2).

Orden obligatorio (N2, N5, H1):

1. `preflight` del diario (clase expansiva): crear una cuenta concede acceso. Sin diario no se toca la base.
2. Código normalizado y leído **sin bloqueo**; si no es canjeable, nada más (ni validación ni Argon2).
3. Usuario y política de contraseña, sólo con un código canjeable. Todavía sin Argon2.
4. Argon2 **fuera de transacción**.
5. Una transacción con el orden de bloqueo emisor -> invitación (el que usará `disable`): A4 bajo bloqueo,
   alta del usuario (la FK `redeemed_by_user_id` de `0062` no es diferible, así que el usuario va **antes**
   del `UPDATE` de la invitación), consumo de la invitación y auditoría `invitations.redeem`.

El servicio no emite sesión: devuelve `Registered` y la ruta la abre. El código, su hash y la contraseña
nunca llegan a la auditoría ni a un mensaje de error.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Union
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    AuditTargetUser,
    ChangeSummary,
)
from melora.audit.store import record
from melora.audit.tombstone import compute_subject_digest
from melora.identity.account_rules import InvalidAccountFieldError, validate_username
from melora.identity.invitation_authority import ACTIVE_STATUS, issuer_can_offer
from melora.identity.passwords import Argon2PasswordHasher, validate_password_policy
from melora.identity.permission_store import PermissionStore
from melora.identity.permissions import Role
from melora.identity.redeem_code import code_hash, normalize_code
from melora.identity.user_provisioning import INSERT_USER_SQL
from melora.platform.errors import DatabaseUnavailableError, WeakPasswordError
from melora.platform.keyring import Keyring
from melora.platform.security_journal.writer import KindClass

_SELECT_INVITATION_SQL = text(
    "SELECT id, created_by_user_id, max_uses, uses, revoked_at, expires_at "
    "FROM invitation WHERE code_hash = :code_hash"
)
_LOCK_ISSUER_SQL = text("SELECT status, role FROM app_user WHERE id = :issuer_id FOR UPDATE")
_LOCK_INVITATION_SQL = text(
    "SELECT created_by_user_id, offered_role FROM invitation WHERE id = :invitation_id FOR UPDATE"
)
_REDEEM_SQL = text(
    "UPDATE invitation SET uses = uses + 1, redeemed_at = :now, redeemed_by_user_id = :user_id "
    "WHERE id = :invitation_id AND uses < max_uses AND revoked_at IS NULL AND expires_at > :now "
    "RETURNING offered_role"
)


@dataclass(frozen=True, slots=True)
class Registered:
    user_id: UUID
    username: str
    role: Role


@dataclass(frozen=True, slots=True)
class InvitationInvalid:
    """Código basura, inexistente, caducado, revocado, usado o con emisor que ya no puede respaldarlo."""


@dataclass(frozen=True, slots=True)
class UsernameInvalid:
    reason: str


@dataclass(frozen=True, slots=True)
class UsernameTaken:
    pass


@dataclass(frozen=True, slots=True)
class PasswordPolicyRejected:
    """Mismo `reason` que `PasswordPolicyViolated` de `POST /me/password`: el mensaje de la política."""

    reason: str


@dataclass(frozen=True, slots=True)
class JournalUnavailableForRegister:
    """B1: registrar es expansivo y el diario no está disponible; no se tocó la base."""


RegisterResult = Union[
    Registered,
    InvitationInvalid,
    UsernameInvalid,
    UsernameTaken,
    PasswordPolicyRejected,
    JournalUnavailableForRegister,
]


class _RollBack(Exception):
    """Sólo deshace la transacción con un resultado ya decidido (no sale del servicio)."""

    def __init__(self, result: RegisterResult) -> None:
        super().__init__()
        self.result = result


class InvitationRegisterService:
    """Una instancia por proceso `api`. `keyring_provider` se lee en cada alta (H1)."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        permission_store: PermissionStore,
        journal_preflight: Callable[[KindClass], Exception | None],
        keyring_provider: Callable[[], Keyring],
        hasher: Argon2PasswordHasher,
        instance_name: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._permission_store = permission_store
        self._journal_preflight = journal_preflight
        self._keyring_provider = keyring_provider
        self._hasher = hasher
        self._instance_name = instance_name
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def register(self, *, raw_code: str, username: str, password: str) -> RegisterResult:
        try:
            journal_failure = self._journal_preflight(KindClass.EXPANSIVE)
        except Exception:  # noqa: BLE001 - la clase expansiva lo lanza; cualquier fallo del diario cuenta igual
            return JournalUnavailableForRegister()
        if journal_failure is not None:
            return JournalUnavailableForRegister()

        normalized = normalize_code(raw_code)
        if normalized is None:
            return InvitationInvalid()
        now = self._now()

        try:
            invitation = await self._read_redeemable(code_hash(normalized), now)
            if invitation is None:
                return InvitationInvalid()

            try:
                validate_username(username)
            except InvalidAccountFieldError as exc:
                return UsernameInvalid(reason=str(exc))
            try:
                validate_password_policy(password, instance_name=self._instance_name)
            except WeakPasswordError as exc:
                return PasswordPolicyRejected(reason=str(exc))

            password_hash = await self._hasher.hash(password)
            return await self._redeem(
                invitation_id=invitation["id"],
                issuer_id=invitation["created_by_user_id"],
                username=username,
                password_hash=password_hash,
                now=now,
            )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo completar el registro: la base de datos no respondió."
            ) from exc

    async def _read_redeemable(self, hashed_code: bytes, now: datetime) -> dict | None:
        async with self._engine.connect() as connection:
            row = (
                (await connection.execute(_SELECT_INVITATION_SQL, {"code_hash": hashed_code}))
                .mappings()
                .first()
            )
        if row is None:
            return None
        if row["revoked_at"] is not None or row["uses"] >= row["max_uses"] or row["expires_at"] <= now:
            return None
        return row

    async def _redeem(
        self,
        *,
        invitation_id: UUID,
        issuer_id: UUID,
        username: str,
        password_hash: str,
        now: datetime,
    ) -> RegisterResult:
        user_id = uuid4()
        keyring = self._keyring_provider()
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    issuer = (
                        (await connection.execute(_LOCK_ISSUER_SQL, {"issuer_id": issuer_id}))
                        .mappings()
                        .first()
                    )
                    locked = (
                        (
                            await connection.execute(
                                _LOCK_INVITATION_SQL, {"invitation_id": invitation_id}
                            )
                        )
                        .mappings()
                        .first()
                    )
                    if issuer is None or locked is None or locked["created_by_user_id"] != issuer_id:
                        raise _RollBack(InvitationInvalid())
                    issuer_role = Role(issuer["role"])
                    offered_role = Role(locked["offered_role"])
                    permissions = await self._permission_store.load(
                        issuer_id, issuer_role, connection=connection
                    )
                    # A4 bajo bloqueo: la misma regla que la vista previa (N4).
                    if not issuer_can_offer(
                        issuer_status=issuer["status"],
                        issuer_role=issuer_role,
                        issuer_effective_permissions=permissions.permissions,
                        offered_role=offered_role,
                    ):
                        raise _RollBack(InvitationInvalid())

                    try:
                        await connection.execute(
                            INSERT_USER_SQL,
                            {
                                "id": user_id,
                                "subject_digest": compute_subject_digest(keyring, user_id),
                                "digest_key_version": keyring.active_version,
                                "username": username,
                                "email": None,
                                "display_name": username,
                                "password_hash": password_hash,
                                "role": offered_role.value,
                                "status": ACTIVE_STATUS,
                                "now": now,
                            },
                        )
                    except IntegrityError:
                        # `ux_app_user_username` es sobre `lower(username)`; tras el error PostgreSQL deja la
                        # transacción abortada, así que se deshace entera y la invitación no se consume.
                        raise _RollBack(UsernameTaken()) from None

                    redeemed = await connection.execute(
                        _REDEEM_SQL, {"now": now, "user_id": user_id, "invitation_id": invitation_id}
                    )
                    if redeemed.mappings().first() is None:
                        # Carrera perdida: deshace también el alta del usuario.
                        raise _RollBack(InvitationInvalid())

                    # `record` y no `best_effort_audit`: un alta sin rastro no debe poder existir.
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.INVITATIONS_REDEEM,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=AuditActor.user(
                                user_id=user_id, display_name=username, role=offered_role
                            ),
                            target_user=AuditTargetUser(
                                user_id=user_id, display_name=username, role=offered_role
                            ),
                            change_summary=ChangeSummary.invitation_role(offered_role),
                            resource=AuditResource(AuditResourceType.INVITE, invitation_id),
                        ),
                    )
        except _RollBack as rollback:
            return rollback.result
        return Registered(user_id=user_id, username=username, role=offered_role)
