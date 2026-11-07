"""Registro por invitación, servicio sin HTTP (M24a-3 S5a, spec m24a-users §4.3, ADR-0039 §2).

Orden obligatorio (N2, N5, H1):

1. `preflight` del diario (clase expansiva): crear una cuenta concede acceso. Sin diario no se toca la base.
2. Código normalizado y leído **sin bloqueo**, con A4 del emisor incluido; si no es canjeable, el intento
   consume cupo de la IP (429 si se supera, si no 400) y nada más (ni validación ni Argon2). Un canjeable
   no consume cupo. El golpe lo da el servicio y no la ruta: así el orden "preflight -> normalizar -> leer
   -> golpe" no puede alterarse desde fuera y la ruta no necesita saber qué es "canjeable".
3. Usuario y política de contraseña, sólo con un código canjeable. Todavía sin Argon2.
3b. R1a: reserva duradera de un intento (`failed_attempts + 1` condicionado al tope) en una transacción corta,
   **antes** de Argon2; sin fila = no canjeable. El canje la devuelve; así hay como mucho
   `max_failed_attempts` hashes por código también en paralelo.
4. Argon2 **fuera de transacción**.
5. Una transacción con el orden de bloqueo emisor -> invitación (el que usará `disable`): A4 bajo bloqueo,
   alta del usuario (la FK `redeemed_by_user_id` de `0062` no es diferible, así que el usuario va **antes**
   del `UPDATE` de la invitación), consumo de la invitación y auditoría `invitations.redeem`.

El servicio no emite sesión: devuelve `Registered` y la ruta la abre. El código, su hash y la contraseña
nunca llegan a la auditoría ni a un mensaje de error.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Union
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    AuditTargetUser,
    ChangeSummary,
    InvitationRevokeCause,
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

logger = logging.getLogger(__name__)

_SELECT_INVITATION_SQL = text(
    "SELECT id, created_by_user_id, offered_role, max_uses, uses, revoked_at, expires_at "
    "FROM invitation WHERE code_hash = :code_hash"
)
_ISSUER_SQL = text("SELECT status, role FROM app_user WHERE id = :issuer_id")
_LOCK_ISSUER_SQL = text("SELECT status, role FROM app_user WHERE id = :issuer_id FOR UPDATE")
_LOCK_INVITATION_SQL = text(
    "SELECT created_by_user_id, offered_role, uses, max_uses, revoked_at, expires_at > now() AS live "
    "FROM invitation WHERE id = :invitation_id FOR UPDATE"
)
# N2: sólo cuenta contra una invitación todavía canjeable (no caducada tampoco); atómico frente a registros
# concurrentes. La caducidad se compara con el reloj de la base, no con uno fijado antes de Argon2.
_COUNT_FAILURE_SQL = text(
    "UPDATE invitation SET failed_attempts = failed_attempts + 1 "
    "WHERE id = :invitation_id AND revoked_at IS NULL AND uses < max_uses AND expires_at > now() "
    "RETURNING failed_attempts, offered_role"
)
# R1a: reserva duradera de un intento **antes** de Argon2. Acota los hashes por código a `max_failed_attempts`
# también con peticiones en paralelo (la lectura sin bloqueo no mira el contador). El éxito la devuelve.
_RESERVE_ATTEMPT_SQL = text(
    "UPDATE invitation SET failed_attempts = failed_attempts + 1 "
    "WHERE id = :invitation_id AND failed_attempts < :max_failed_attempts AND revoked_at IS NULL "
    "AND uses < max_uses AND expires_at > now() "
    "RETURNING failed_attempts, offered_role"
)
# R5: la autorrevocación relee el contador real (las reservas de otras peticiones cuentan) y no toca una
# invitación ya canjeada; sólo con fila devuelta se audita. La hora es la de la base.
_AUTO_REVOKE_SQL = text(
    "UPDATE invitation SET revoked_at = now() WHERE id = :invitation_id AND revoked_at IS NULL "
    "AND uses < max_uses AND failed_attempts >= :max_failed_attempts "
    "RETURNING offered_role"
)
_REDEEM_SQL = text(
    "UPDATE invitation SET uses = uses + 1, failed_attempts = failed_attempts - 1, "
    "redeemed_at = :now, redeemed_by_user_id = :user_id "
    "WHERE id = :invitation_id AND uses < max_uses AND revoked_at IS NULL AND expires_at > now() "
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
class RateLimited:
    """N2: demasiados intentos con códigos no canjeables desde esa IP; `retry_after_seconds` > 0."""

    retry_after_seconds: int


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
    RateLimited,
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
        unredeemable_hit: Callable[[str], tuple[bool, int]],
        max_failed_attempts: int,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._permission_store = permission_store
        self._journal_preflight = journal_preflight
        self._keyring_provider = keyring_provider
        self._hasher = hasher
        self._instance_name = instance_name
        self._unredeemable_hit = unredeemable_hit
        self._max_failed_attempts = max_failed_attempts
        self._now = clock or (lambda: datetime.now(timezone.utc))

    def _reject_unredeemable(self, client_key: str) -> RegisterResult:
        """Un intento con código no canjeable consume cupo de la IP; superado, 429 en vez de 400."""
        allowed, retry_after_seconds = self._unredeemable_hit(client_key)
        if not allowed:
            return RateLimited(retry_after_seconds=retry_after_seconds)
        return InvitationInvalid()

    async def register(
        self, *, raw_code: str, username: str, password: str, client_key: str
    ) -> RegisterResult:
        try:
            journal_failure = self._journal_preflight(KindClass.EXPANSIVE)
        except Exception:  # noqa: BLE001 - la clase expansiva lo lanza; cualquier fallo del diario cuenta igual
            return JournalUnavailableForRegister()
        if journal_failure is not None:
            return JournalUnavailableForRegister()

        normalized = normalize_code(raw_code)
        if normalized is None:
            return self._reject_unredeemable(client_key)
        now = self._now()

        try:
            invitation = await self._read_redeemable(code_hash(normalized), now)
            if invitation is None:
                return self._reject_unredeemable(client_key)

            try:
                validate_username(username)
            except InvalidAccountFieldError as exc:
                return UsernameInvalid(reason=str(exc))
            try:
                validate_password_policy(password, instance_name=self._instance_name)
            except WeakPasswordError as exc:
                await self._count_failure(invitation["id"])
                return PasswordPolicyRejected(reason=str(exc))

            if not await self._reserve_attempt(invitation["id"]):
                # Otra petición en paralelo agotó el tope o consumió el código: ya no es canjeable. Reservas
                # no devueltas (petición cortada, error de Argon2 o de base) pueden haber dejado el contador
                # en el tope sin pasar por la autorrevocación: se completa aquí para que el estado sea coherente.
                await self._revoke_if_exhausted(invitation["id"])
                return self._reject_unredeemable(client_key)

            password_hash = await self._hasher.hash(password)
            result = await self._redeem(
                invitation_id=invitation["id"],
                issuer_id=invitation["created_by_user_id"],
                username=username,
                password_hash=password_hash,
            )
            if isinstance(result, UsernameTaken):
                # El fallo ya está contado por la reserva; sólo falta revocar si el contador real alcanzó el
                # tope. Después del rollback de `_redeem`: una transacción nueva, no la que se deshizo.
                await self._revoke_if_exhausted(invitation["id"])
            elif isinstance(result, InvitationInvalid):
                # I2: la revalidación bajo bloqueo falló; cuenta como "reserva sin fila" para el cupo de la IP.
                return self._reject_unredeemable(client_key)
            return result
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo completar el registro: la base de datos no respondió."
            ) from exc

    async def _reserve_attempt(self, invitation_id: UUID) -> bool:
        """Reserva un intento de forma atómica; `False` si ya no queda ninguno. Un fallo de la base se propaga."""
        async with self._engine.connect() as connection:
            async with connection.begin():
                row = (
                    (
                        await connection.execute(
                            _RESERVE_ATTEMPT_SQL,
                            {
                                "invitation_id": invitation_id,
                                "max_failed_attempts": self._max_failed_attempts,
                            },
                        )
                    )
                    .mappings()
                    .first()
                )
        return row is not None

    async def _revoke_if_exhausted(self, invitation_id: UUID) -> None:
        """Como `_count_failure` pero sin sumar: el intento ya se contó al reservarlo. Mismo criterio de error.

        No decide con el valor reservado (incluye reservas en curso de otras peticiones): la sentencia relee
        el contador real y sólo revoca una invitación sin canjear.
        """
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await self._auto_revoke(connection, invitation_id)
        except (OSError, SQLAlchemyError):
            logger.warning("registro: no se pudo revocar una invitación agotada")

    async def _auto_revoke(self, connection: AsyncConnection, invitation_id: UUID) -> None:
        revoked = (
            (
                await connection.execute(
                    _AUTO_REVOKE_SQL,
                    {"invitation_id": invitation_id, "max_failed_attempts": self._max_failed_attempts},
                )
            )
            .mappings()
            .first()
        )
        if revoked is None:
            return
        offered_role = Role(revoked["offered_role"])
        # `record` y no `best_effort_audit`: una revocación sin rastro no debe poder existir.
        await record(
            connection,
            AuditEntry(
                action=AuditAction.INVITATIONS_REVOKE,
                outcome=AuditOutcome.SUCCEEDED,
                actor=AuditActor.system(),
                change_summary=ChangeSummary.invitation_revoked(
                    offered_role, InvitationRevokeCause.FAILED_ATTEMPTS
                ),
                resource=AuditResource(AuditResourceType.INVITE, invitation_id),
            ),
        )

    async def _count_failure(self, invitation_id: UUID) -> None:
        """N2: suma un fallo a la invitación y, al llegar al tope, la revoca y lo audita (actor `system`).

        Un fallo de la base aquí no cambia lo que ve el cliente: el resultado original (409/400) es una
        respuesta válida y convertirla en 503 sólo porque el contador no se pudo escribir confundiría a quien
        reintenta. Se avisa sin parámetros y la revocación se retrasa al siguiente fallo.
        """
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    counted = (
                        (await connection.execute(_COUNT_FAILURE_SQL, {"invitation_id": invitation_id}))
                        .mappings()
                        .first()
                    )
                    if counted is None or counted["failed_attempts"] < self._max_failed_attempts:
                        return
                    await self._auto_revoke(connection, invitation_id)
        except (OSError, SQLAlchemyError):
            logger.warning("registro: no se pudo contar el intento fallido de una invitación")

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
            # N2: "canjeable" incluye A4 del emisor (misma regla que la vista previa), sin bloqueo; la
            # revalidación bajo bloqueo de `_redeem` sigue siendo la que manda. Se copia lo mínimo de
            # `invitation_preview` porque allí la consulta y los motivos van entrelazados.
            issuer = (
                (await connection.execute(_ISSUER_SQL, {"issuer_id": row["created_by_user_id"]}))
                .mappings()
                .first()
            )
            if issuer is None:
                return None
            issuer_role = Role(issuer["role"])
            permissions = await self._permission_store.load(
                row["created_by_user_id"], issuer_role, connection=connection
            )
        if not issuer_can_offer(
            issuer_status=issuer["status"],
            issuer_role=issuer_role,
            issuer_effective_permissions=permissions.permissions,
            offered_role=Role(row["offered_role"]),
        ):
            return None
        return row

    async def _redeem(
        self,
        *,
        invitation_id: UUID,
        issuer_id: UUID,
        username: str,
        password_hash: str,
    ) -> RegisterResult:
        user_id = uuid4()
        # Tras Argon2 y la cola del semáforo: `redeemed_at` y `created_at` llevan la hora del canje, no la
        # de la petición. La vigencia la decide `now()` de SQL en las sentencias.
        now = self._now()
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
                    # Revalidar bajo bloqueo y **antes** del INSERT: si otro canjeó mientras esperábamos, un
                    # nombre repetido no puede salir como 409 con un código ya gastado (oráculo de nombres).
                    if (
                        locked["uses"] >= locked["max_uses"]
                        or locked["revoked_at"] is not None
                        or not locked["live"]
                    ):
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
