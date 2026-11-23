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
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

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
# Contar un fallo sólo cuenta contra un reset todavía canjeable; la caducidad es la del reloj de la base.
_COUNT_FAILURE_SQL = text(
    "UPDATE credential_reset SET failed_attempts = failed_attempts + 1 "
    "WHERE id = :reset_id AND revoked_at IS NULL AND used_at IS NULL AND expires_at > now() "
    "RETURNING failed_attempts"
)
# Reserva duradera de un intento **antes** de Argon2 (como `invitation_register`): acota los hashes por código a
# `max_failed_attempts` también en paralelo. El éxito la devuelve en `_CONSUME_RESET_SQL`.
_RESERVE_ATTEMPT_SQL = text(
    "UPDATE credential_reset SET failed_attempts = failed_attempts + 1 "
    "WHERE id = :reset_id AND failed_attempts < :max_failed_attempts AND revoked_at IS NULL "
    "AND used_at IS NULL AND expires_at > now() "
    "RETURNING failed_attempts"
)
# Relee el contador real (las reservas de otras peticiones cuentan); no toca un reset ya canjeado, revocado ni
# caducado (una revocación de algo que ya no sirve no merece rastro). Sólo con fila devuelta se audita.
_AUTO_REVOKE_SQL = text(
    "UPDATE credential_reset SET revoked_at = now() WHERE id = :reset_id AND revoked_at IS NULL "
    "AND used_at IS NULL AND expires_at > now() AND failed_attempts >= :max_failed_attempts "
    "RETURNING user_id, (SELECT display_name FROM app_user WHERE id = credential_reset.user_id) AS display_name, "
    "(SELECT role FROM app_user WHERE id = credential_reset.user_id) AS role"
)
_LOCK_USER_SQL = text("SELECT id, role, status, display_name FROM app_user WHERE id = :user_id FOR UPDATE")
_LOCK_RESET_SQL = text(
    "SELECT user_id, created_by_user_id, revoked_at, used_at, expires_at > now() AS live "
    "FROM credential_reset WHERE id = :reset_id FOR UPDATE"
)
_CONSUME_RESET_SQL = text(
    "UPDATE credential_reset SET used_at = :now, failed_attempts = failed_attempts - 1 "
    "WHERE id = :reset_id AND used_at IS NULL AND revoked_at IS NULL RETURNING id"
)
_UPDATE_PASSWORD_SQL = text(
    "UPDATE app_user SET password_hash = :password_hash, credential_state = 'ok', "
    "updated_at = :now WHERE id = :user_id"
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


@dataclass(frozen=True, slots=True)
class RateLimited:
    """Demasiados intentos con códigos no canjeables desde esa IP; `retry_after_seconds` > 0."""

    retry_after_seconds: int


CredentialResetRedeemResult = Union[CredentialResetRedeemed, ResetInvalid, RateLimited]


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
        unredeemable_hit: Callable[[str], tuple[bool, int]],
        max_failed_attempts: int,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._unredeemable_hit = unredeemable_hit
        self._max_failed_attempts = max_failed_attempts
        self._engine = engine
        self._permission_store = permission_store
        self._hasher = hasher
        self._instance_name = instance_name
        self._journal_preflight = journal_preflight
        self._journal_flush = journal_flush
        self._now = clock or (lambda: datetime.now(timezone.utc))

    def _reject_unredeemable(self, client_key: str) -> CredentialResetRedeemResult:
        """Un intento con código no canjeable consume cupo de la IP; superado, 429 en vez de 400."""
        allowed, retry_after_seconds = self._unredeemable_hit(client_key)
        if not allowed:
            return RateLimited(retry_after_seconds=retry_after_seconds)
        return ResetInvalid()

    async def redeem(
        self, *, raw_code: str, new_password: str, client_key: str
    ) -> CredentialResetRedeemResult:
        normalized = normalize_code(raw_code)
        if normalized is None:
            return self._reject_unredeemable(client_key)
        try:
            async with self._engine.connect() as connection:
                reset = (
                    (await connection.execute(_SELECT_REDEEMABLE_SQL, {"token_hash": code_hash(normalized)}))
                    .mappings()
                    .first()
                )
            if reset is None:
                return self._reject_unredeemable(client_key)
            try:
                validate_password_policy(new_password, instance_name=self._instance_name)
            except WeakPasswordError:
                await self._count_failure(reset["id"])
                return ResetInvalid()

            if not await self._reserve_attempt(reset["id"]):
                # Otra petición agotó el tope o canjeó el código. Reservas no devueltas (petición cortada,
                # error de Argon2 o de base) pueden haber dejado el contador en el tope sin revocar.
                await self._revoke_if_exhausted(reset["id"])
                return self._reject_unredeemable(client_key)

            new_hash = await self._hasher.hash(new_password)
            journal_failure = self._preflight()
            result = await self._redeem(
                reset_id=reset["id"],
                target_id=reset["user_id"],
                issuer_id=reset["created_by_user_id"],
                new_hash=new_hash,
            )
            if isinstance(result, ResetInvalid):
                # La revalidación bajo bloqueo falló: la reserva se queda como fallo contado; se completa la
                # revocación si llegó al tope y cuenta como "sin fila" para el cupo de la IP.
                await self._revoke_if_exhausted(reset["id"])
                return self._reject_unredeemable(client_key)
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

    async def _reserve_attempt(self, reset_id: UUID) -> bool:
        """Reserva un intento de forma atómica; `False` si ya no queda ninguno. Un fallo de la base se propaga."""
        async with self._engine.connect() as connection:
            async with connection.begin():
                row = (
                    (
                        await connection.execute(
                            _RESERVE_ATTEMPT_SQL,
                            {"reset_id": reset_id, "max_failed_attempts": self._max_failed_attempts},
                        )
                    )
                    .mappings()
                    .first()
                )
        return row is not None

    async def _count_failure(self, reset_id: UUID) -> None:
        """Suma un fallo (contraseña rechazada) y, al llegar al tope, revoca y audita (actor `system`).

        Un fallo de la base aquí no cambia lo que ve el cliente: el 400 es una respuesta válida y se avisa sin
        parámetros; la revocación se retrasa al siguiente fallo.
        """
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    counted = (
                        (await connection.execute(_COUNT_FAILURE_SQL, {"reset_id": reset_id}))
                        .mappings()
                        .first()
                    )
                    if counted is None or counted["failed_attempts"] < self._max_failed_attempts:
                        return
                    await self._auto_revoke(connection, reset_id)
        except (OSError, SQLAlchemyError):
            logger.warning("auth.credential_reset: no se pudo contar el intento fallido de un reset")

    async def _revoke_if_exhausted(self, reset_id: UUID) -> None:
        """Como `_count_failure` pero sin sumar: el intento ya se contó al reservarlo."""
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await self._auto_revoke(connection, reset_id)
        except (OSError, SQLAlchemyError):
            logger.warning("auth.credential_reset: no se pudo revocar un reset agotado")

    async def _auto_revoke(self, connection: AsyncConnection, reset_id: UUID) -> None:
        revoked = (
            (
                await connection.execute(
                    _AUTO_REVOKE_SQL,
                    {"reset_id": reset_id, "max_failed_attempts": self._max_failed_attempts},
                )
            )
            .mappings()
            .first()
        )
        if revoked is None:
            return
        # `record` y no `best_effort_audit`: una revocación sin rastro no debe poder existir.
        await record(
            connection,
            AuditEntry(
                action=AuditAction.USERS_CREDENTIAL_RESET_REVOKED,
                outcome=AuditOutcome.SUCCEEDED,
                actor=AuditActor.system(),
                target_user=AuditTargetUser(
                    user_id=revoked["user_id"],
                    display_name=revoked["display_name"],
                    role=Role(revoked["role"]),
                ),
                change_summary=ChangeSummary.credential_reset_revoked(CredentialResetRevokeCause.FAILED_ATTEMPTS),
            ),
        )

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
