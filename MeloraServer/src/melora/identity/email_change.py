"""Cambio o borrado del propio email, `PATCH /api/v1/me/email` (M24a-1b S1, ADR-0039 §5).

Dos fases, como `password_change.py`:

1. **Fuera de transacción**: sintaxis del correo (si falla, ni se toca la base) y verificación de la
   contraseña actual con Argon2id, que no debe sostener un candado.
2. **Una transacción**: `FOR UPDATE` de la propia fila `app_user`, `UPDATE` del correo, `reauth_at` de la
   sesión actual y auditoría `users.email.changed` sin valores.

No revoca sesiones (un correo no es una credencial: no hay login por email, D-75) y no va al diario de
seguridad. La unicidad la decide el índice `ux_app_user_email` (`lower(email)`), no una consulta previa: dos
peticiones simultáneas con el mismo correo no pueden pasar las dos.

Nunca se registra un correo ni una contraseña. Un error de SQLAlchemy lleva los parámetros de la sentencia
(el correo nuevo), así que el llamante recibe `DatabaseUnavailableError` con mensaje fijo.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Union
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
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
from melora.identity.account_rules import InvalidAccountFieldError, validate_email
from melora.identity.passwords import Argon2PasswordHasher
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_EMAIL_UNIQUE_INDEX = "ux_app_user_email"

_SELECT_PASSWORD_HASH_SQL = text("SELECT password_hash, status FROM app_user WHERE id = :user_id")
# `FOR UPDATE`: dos cambios simultáneos de la misma cuenta se serializan aquí.
_LOCK_USER_SQL = text("SELECT password_hash, status FROM app_user WHERE id = :user_id FOR UPDATE")
_UPDATE_EMAIL_SQL = text("UPDATE app_user SET email = :email, updated_at = :now WHERE id = :user_id")
# `revoked_at IS NULL`: mismo criterio que `password_change.py` y `identity/reauth.py`.
_STAMP_REAUTH_SQL = text(
    "UPDATE session SET reauth_at = :now WHERE id = :session_id AND user_id = :user_id "
    "AND revoked_at IS NULL"
)


@dataclass(frozen=True, slots=True)
class EmailChanged:
    pass


@dataclass(frozen=True, slots=True)
class EmailInvalid:
    """Sintaxis o longitud. `reason` es el mensaje de la regla, sin el correo."""

    reason: str


@dataclass(frozen=True, slots=True)
class EmailTaken:
    """Otra cuenta tiene ese correo (sin distinguir mayúsculas)."""


@dataclass(frozen=True, slots=True)
class CurrentPasswordRejected:
    """No dice si falló la contraseña, la cuenta o la sesión."""


@dataclass(frozen=True, slots=True)
class SessionRevoked:
    """La sesión se revocó durante el cambio: no es una contraseña errónea (la ruta responde 401)."""


EmailChangeResult = Union[EmailChanged, EmailInvalid, EmailTaken, CurrentPasswordRejected, SessionRevoked]

_UNIQUE_VIOLATION_SQLSTATE = "23505"


class _SessionGone(Exception):
    """La sesión que pide el cambio ya no está viva; sólo existe para deshacer la transacción."""


def _is_email_unique_violation(exc: IntegrityError) -> bool:
    """SQLSTATE `23505` y `constraint_name` del error de asyncpg, no el texto del mensaje.

    SQLAlchemy envuelve el error de asyncpg en un adaptador (`exc.orig`) que expone `sqlstate`; el original,
    con `constraint_name`, está en `exc.orig.__cause__`. El texto sólo se mira si ninguno de los dos
    trae el nombre de la restricción.
    """
    candidates = (exc.orig, getattr(exc.orig, "__cause__", None))
    sqlstate = next((s for c in candidates if (s := getattr(c, "sqlstate", None))), None)
    constraint_name = next(
        (n for c in candidates if (n := getattr(c, "constraint_name", None))), None
    )
    if constraint_name is not None:
        return sqlstate in (None, _UNIQUE_VIOLATION_SQLSTATE) and constraint_name == _EMAIL_UNIQUE_INDEX
    return _EMAIL_UNIQUE_INDEX in str(exc.orig)


def normalize_email(raw: str | None) -> str | None:
    """`None` o vacío tras recortar significa «sin correo». Lanza `InvalidAccountFieldError`."""
    if raw is None:
        return None
    trimmed = raw.strip()
    if not trimmed:
        return None
    validate_email(trimmed)
    return trimmed


class EmailChangeService:
    """Una instancia por proceso `api`; comparte el `Argon2PasswordHasher` del login."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        hasher: Argon2PasswordHasher,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._hasher = hasher
        self._now = clock or (lambda: datetime.now(timezone.utc))
        # Calculada aquí para que la primera petición no pague un hashing extra que la distinga.
        self._decoy_hash: str = hasher.hash_sync(secrets.token_urlsafe(32))

    async def change_email(
        self, *, user_id: UUID, session_id: UUID, current_password: str, email: str | None
    ) -> EmailChangeResult:
        try:
            new_email = normalize_email(email)
        except InvalidAccountFieldError as exc:
            return EmailInvalid(reason=str(exc))

        try:
            return await self._change(
                user_id=user_id,
                session_id=session_id,
                current_password=current_password,
                new_email=new_email,
            )
        except _SessionGone:
            return SessionRevoked()
        except IntegrityError as exc:
            if _is_email_unique_violation(exc):
                return EmailTaken()
            raise DatabaseUnavailableError(
                "No se pudo cambiar el correo: la base de datos no respondió."
            ) from exc
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo cambiar el correo: la base de datos no respondió."
            ) from exc

    async def _change(
        self, *, user_id: UUID, session_id: UUID, current_password: str, new_email: str | None
    ) -> EmailChangeResult:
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

        # Fase 2.
        now = self._now()
        async with self._engine.connect() as connection:
            async with connection.begin():
                locked = (
                    await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})
                ).mappings().first()
                # Otro cambio de contraseña ganó la carrera: la que se verificó ya no es la actual.
                if (
                    locked is None
                    or locked["status"] != "active"
                    or locked["password_hash"] != verified_hash
                ):
                    return CurrentPasswordRejected()
                await connection.execute(
                    _UPDATE_EMAIL_SQL, {"email": new_email, "now": now, "user_id": user_id}
                )
                stamped = await connection.execute(
                    _STAMP_REAUTH_SQL, {"now": now, "session_id": session_id, "user_id": user_id}
                )
                if stamped.rowcount == 0:
                    # La sesión se revocó mientras tanto: la excepción deshace el `UPDATE` del correo.
                    raise _SessionGone
                actor = await load_audit_actor(connection, user_id=user_id, session_id=session_id)
                # `record` y no `best_effort_audit`: si la entrada falla, el cambio entero se deshace.
                await record(
                    connection,
                    AuditEntry(
                        action=AuditAction.USERS_EMAIL_CHANGED,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=actor,
                        change_summary=ChangeSummary.personal_field_changed(PersonalField.EMAIL),
                    ),
                )
        return EmailChanged()
