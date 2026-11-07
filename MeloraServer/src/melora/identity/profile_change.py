"""Cambio del propio nombre para mostrar, `PATCH /api/v1/me/profile` (M24a-1b S2).

`app_user.display_name` es `NOT NULL` y las dos vías de alta lo inicializan con el `username`
(`bootstrap.py`, `user_provisioning.py`). Por eso `null` en la petición significa «volver al nombre de
usuario» y se guarda `username`, no `NULL`: `/me/bootstrap` sigue emitiendo siempre un `str`. Un texto vacío
tras recortar es `400`, no `null`: borrar el campo se pide con `null` de forma explícita.

Una transacción: `FOR UPDATE` de la propia fila, y si el valor no cambia no se escribe nada (ni `updated_at`
ni auditoría: no hubo cambio que auditar). Sin diario de seguridad, sin tocar sesiones.

Nunca se registra el nombre. Un error de SQLAlchemy lleva los parámetros de la sentencia, así que el llamante
recibe `DatabaseUnavailableError` con mensaje fijo.
"""

from __future__ import annotations

from collections.abc import Callable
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
from melora.identity.account_rules import InvalidAccountFieldError, validate_display_name
from melora.platform.errors import DatabaseUnavailableError

_LOCK_USER_SQL = text(
    "SELECT username, display_name, status FROM app_user WHERE id = :user_id FOR UPDATE"
)
_UPDATE_DISPLAY_NAME_SQL = text(
    "UPDATE app_user SET display_name = :display_name, updated_at = :now WHERE id = :user_id"
)


@dataclass(frozen=True, slots=True)
class DisplayNameChanged:
    """También cuando el valor ya era ese: el resultado para el cliente es el mismo."""


@dataclass(frozen=True, slots=True)
class DisplayNameInvalid:
    """`reason` es el mensaje de la regla, sin el nombre."""

    reason: str


@dataclass(frozen=True, slots=True)
class AccountUnavailable:
    """La cuenta ya no existe o no está activa."""


ProfileChangeResult = Union[DisplayNameChanged, DisplayNameInvalid, AccountUnavailable]


def normalize_display_name(raw: str | None) -> str | None:
    """`None` se queda en `None` (restablecer). Lanza `InvalidAccountFieldError`."""
    if raw is None:
        return None
    trimmed = raw.strip()
    validate_display_name(trimmed)
    return trimmed


class ProfileChangeService:
    def __init__(
        self, *, engine: AsyncEngine, clock: Callable[[], datetime] | None = None
    ) -> None:
        self._engine = engine
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def change_display_name(
        self, *, user_id: UUID, session_id: UUID, display_name: str | None
    ) -> ProfileChangeResult:
        try:
            requested = normalize_display_name(display_name)
        except InvalidAccountFieldError as exc:
            return DisplayNameInvalid(reason=str(exc))

        try:
            return await self._change(
                user_id=user_id, session_id=session_id, requested=requested
            )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo cambiar el nombre: la base de datos no respondió."
            ) from exc

    async def _change(
        self, *, user_id: UUID, session_id: UUID, requested: str | None
    ) -> ProfileChangeResult:
        async with self._engine.connect() as connection:
            async with connection.begin():
                row = (
                    await connection.execute(_LOCK_USER_SQL, {"user_id": user_id})
                ).mappings().first()
                if row is None or row["status"] != "active":
                    return AccountUnavailable()
                new_value = row["username"] if requested is None else requested
                if new_value == row["display_name"]:
                    return DisplayNameChanged()
                # Antes del UPDATE: la foto del actor lleva el nombre de antes del cambio, no el nuevo.
                actor = await load_audit_actor(connection, user_id=user_id, session_id=session_id)
                await connection.execute(
                    _UPDATE_DISPLAY_NAME_SQL,
                    {"display_name": new_value, "now": self._now(), "user_id": user_id},
                )
                # `record` y no `best_effort_audit`: si la entrada falla, el cambio entero se deshace.
                await record(
                    connection,
                    AuditEntry(
                        action=AuditAction.USERS_PROFILE_CHANGED,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=actor,
                        change_summary=ChangeSummary.personal_field_changed(
                            PersonalField.DISPLAY_NAME
                        ),
                    ),
                )
        return DisplayNameChanged()
