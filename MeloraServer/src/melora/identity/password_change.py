"""Cambio de la propia contraseña, `POST /api/v1/me/password` (M24a §1.4, ADR-0039 §5).

Tres fases, en este orden y por esta razón:

1. **Fuera de transacción**, porque Argon2id tarda cientos de milisegundos y no debe
   sostener un candado: política de la nueva (si falla, ni se calcula nada), verificación
   de la actual, hash de la nueva y `preflight` del diario de seguridad.
2. **Una transacción**: `FOR UPDATE` de la propia fila `app_user`, hash nuevo, `reauth_at`
   de la sesión actual, revocación de **todas las demás** sesiones y familias de refresh,
   auditoría y, lo último, `stage` del diario (el orden de bloqueo N5 de ADR-0039 §6).
3. **Tras el commit**: `flush` del diario.

`credential_changed` es una clase restrictiva (B1): si el diario no está disponible la
contraseña se cambia igualmente y el fallo se anota; la línea queda pendiente y la recoge el
vaciado periódico. Negarse a cambiar una credencial por un fallo del diario dejaría a quien
sospecha que se la han robado sin poder cerrar la puerta.

Nunca se registra una contraseña, su longitud ni un hash. Un error de SQLAlchemy lleva los
parámetros de la sentencia (el hash nuevo, en el `UPDATE`), así que el llamante recibe
`DatabaseUnavailableError` con mensaje fijo; la ruta nunca escribe `str(exc)` ni `__cause__`.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Union
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    ChangeSummary,
    PersonalField,
)
from melora.audit.store import record
from melora.identity.account_events_notify import notify_sessions_revoked
from melora.identity.passwords import Argon2PasswordHasher, validate_password_policy
from melora.platform.errors import DatabaseUnavailableError, WeakPasswordError
from melora.platform.security_journal.writer import stage

logger = logging.getLogger(__name__)

#: `revoke_reason` de las sesiones y familias que cierra un cambio de contraseña.
REVOKE_REASON_PASSWORD_CHANGED = "password_changed"

#: Mismo rechazo (400 `auth.password_policy`) que una contraseña débil; el mensaje no lleva datos.
NEW_PASSWORD_SAME_AS_CURRENT_REASON = "La contraseña nueva debe ser distinta de la actual."

_JOURNAL_KIND = "credential_changed"
_JOURNAL_PAYLOAD = {"via": "self"}

# `FOR UPDATE`: dos cambios simultáneos de la misma cuenta se serializan aquí.
_LOCK_USER_SQL = text("SELECT password_hash, status FROM app_user WHERE id = :user_id FOR UPDATE")
_SELECT_PASSWORD_HASH_SQL = text("SELECT password_hash, status FROM app_user WHERE id = :user_id")
_UPDATE_PASSWORD_SQL = text(
    "UPDATE app_user SET password_hash = :password_hash, credential_state = 'ok', "
    "updated_at = :now WHERE id = :user_id"
)
# `revoked_at IS NULL`: una sesión revocada entre la validación y esta escritura no debe quedar
# reautenticada (mismo criterio que `identity/reauth.py`).
_STAMP_REAUTH_SQL = text(
    "UPDATE session SET reauth_at = :now WHERE id = :session_id AND user_id = :user_id "
    "AND revoked_at IS NULL"
)
_REVOKE_OTHER_SESSIONS_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason "
    "WHERE user_id = :user_id AND revoked_at IS NULL AND id != :session_id RETURNING id"
)
# Todas las familias de las demás sesiones, no sólo las recién revocadas: una familia viva cuya
# sesión ya constaba revocada seguiría siendo una credencial válida para quien la robó.
_REVOKE_OTHER_REFRESH_TOKENS_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, revoke_reason = :reason "
    "WHERE status != 'revoked' AND session_id IN "
    "(SELECT id FROM session WHERE user_id = :user_id AND id != :session_id)"
)


@dataclass(frozen=True, slots=True)
class PasswordChanged:
    pass


@dataclass(frozen=True, slots=True)
class PasswordPolicyViolated:
    """La nueva no cumple ADR-0006 §4. `reason` es el mensaje de la política, sin la contraseña."""

    reason: str


@dataclass(frozen=True, slots=True)
class CurrentPasswordRejected:
    """No dice si falló la contraseña, la cuenta o la sesión."""


PasswordChangeResult = Union[PasswordChanged, PasswordPolicyViolated, CurrentPasswordRejected]


class _SessionGone(Exception):
    """La sesión que pide el cambio ya no está viva; sólo existe para deshacer la transacción."""


class PasswordChangeService:
    """Una instancia por proceso `api`; comparte el `Argon2PasswordHasher` del login.

    `journal_preflight` devuelve el fallo del diario o `None`; `journal_flush` anexa las líneas
    pendientes. Se inyectan porque dependen del llavero y del directorio de la instancia, que
    sólo conoce `app.py`.
    """

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        hasher: Argon2PasswordHasher,
        instance_name: str,
        journal_preflight: Callable[[], Exception | None],
        journal_flush: Callable[[], Awaitable[object]],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._hasher = hasher
        self._instance_name = instance_name
        self._journal_preflight = journal_preflight
        self._journal_flush = journal_flush
        self._now = clock or (lambda: datetime.now(timezone.utc))
        # Calculada aquí para que la primera petición no pague un hashing extra que la distinga.
        self._decoy_hash: str = hasher.hash_sync(secrets.token_urlsafe(32))

    async def change_password(
        self, *, user_id: UUID, session_id: UUID, current_password: str, new_password: str
    ) -> PasswordChangeResult:
        try:
            validate_password_policy(new_password, instance_name=self._instance_name)
        except WeakPasswordError as exc:
            return PasswordPolicyViolated(reason=str(exc))

        try:
            return await self._change(
                user_id=user_id,
                session_id=session_id,
                current_password=current_password,
                new_password=new_password,
            )
        except _SessionGone:
            return CurrentPasswordRejected()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo cambiar la contraseña: la base de datos no respondió."
            ) from exc

    async def _change(
        self, *, user_id: UUID, session_id: UUID, current_password: str, new_password: str
    ) -> PasswordChangeResult:
        # Fase 1.
        async with self._engine.connect() as connection:
            row = (
                await connection.execute(_SELECT_PASSWORD_HASH_SQL, {"user_id": user_id})
            ).mappings().first()
        if row is None:
            await self._hasher.verify(current_password, self._decoy_hash)
            return CurrentPasswordRejected()
        verified_hash = row["password_hash"]
        matches = await self._hasher.verify(current_password, verified_hash)
        if not (matches and row["status"] == "active"):
            return CurrentPasswordRejected()
        # Cambiar la contraseña por la misma limpiaría `credential_state` sin que nada cambiara: la
        # marca del break-glass dejaría de ser fiable. Se verifica la nueva contra el hash ya
        # verificado (y no con `==`) para respetar cualquier normalización del hasher.
        if await self._hasher.verify(new_password, verified_hash):
            return PasswordPolicyViolated(reason=NEW_PASSWORD_SAME_AS_CURRENT_REASON)

        new_hash = await self._hasher.hash(new_password)
        journal_failure = self._preflight()

        # Fase 2.
        now = self._now()
        async with self._engine.connect() as connection:
            async with connection.begin():
                locked = (
                    await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})
                ).mappings().first()
                # Otro cambio ganó la carrera entre la verificación y el candado: la contraseña
                # que se verificó ya no es la actual.
                if (
                    locked is None
                    or locked["status"] != "active"
                    or locked["password_hash"] != verified_hash
                ):
                    return CurrentPasswordRejected()
                await connection.execute(
                    _UPDATE_PASSWORD_SQL,
                    {"password_hash": new_hash, "now": now, "user_id": user_id},
                )
                stamped = await connection.execute(
                    _STAMP_REAUTH_SQL, {"now": now, "session_id": session_id, "user_id": user_id}
                )
                if stamped.rowcount == 0:
                    # La sesión se revocó mientras tanto: la excepción fuerza el rollback del
                    # `UPDATE` de la contraseña, que ya se ejecutó.
                    raise _SessionGone
                revocation = {
                    "now": now,
                    "reason": REVOKE_REASON_PASSWORD_CHANGED,
                    "user_id": user_id,
                    "session_id": session_id,
                }
                revoked = await connection.execute(_REVOKE_OTHER_SESSIONS_SQL, revocation)
                revoked_ids = [row["id"] for row in revoked.mappings()]
                await connection.execute(_REVOKE_OTHER_REFRESH_TOKENS_SQL, revocation)
                await notify_sessions_revoked(
                    connection, user_id, revoked_ids, REVOKE_REASON_PASSWORD_CHANGED
                )
                actor = await load_audit_actor(
                    connection, user_id=user_id, session_id=session_id
                )
                # `record` y no `best_effort_audit`: un cambio de credencial sin rastro no debe
                # poder existir; si la entrada falla, la transacción entera se deshace.
                await record(
                    connection,
                    AuditEntry(
                        action=AuditAction.USERS_PASSWORD_CHANGED,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=actor,
                        change_summary=ChangeSummary.personal_field_changed(PersonalField.PASSWORD),
                    ),
                )
                # Lo último que bloquea la transacción (N5).
                await stage(connection, _JOURNAL_KIND, _JOURNAL_PAYLOAD, user_id=user_id)

        # Fase 3.
        if journal_failure is not None:
            logger.warning(
                "me.password: diario no disponible, la linea queda pendiente error=%s",
                type(journal_failure).__name__,
            )
        await self._flush_journal()
        return PasswordChanged()

    def _preflight(self) -> Exception | None:
        try:
            return self._journal_preflight()
        except Exception as exc:  # noqa: BLE001 - un llavero que no carga es un fallo del diario
            return exc

    async def _flush_journal(self) -> None:
        try:
            await self._journal_flush()
        except Exception as exc:  # noqa: BLE001 - la contraseña ya cambio; solo la clase al log
            logger.error("me.password: vaciado del diario fallido error=%s", type(exc).__name__)
