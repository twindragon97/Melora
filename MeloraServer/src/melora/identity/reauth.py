"""Reautenticación para operaciones críticas (ADR-0006 §8).

Domain puro (ADR-0010 §1.4): nada de FastAPI aquí. La capa HTTP traduce el
resultado de `ReauthService.reauthenticate` y aplica `reauth_is_fresh` a la
sesión que ya validó `require_session`.

Dos piezas separadas a propósito:

- `ReauthService` **escribe** `session.reauth_at`, y solo si la contraseña de
  la cuenta dueña de la sesión es correcta.
- `reauth_is_fresh` **decide**, y es una función pura: la frescura se calcula en
  el servidor y por petición (§8) a partir de la columna, nunca de algo que el
  cliente diga o recuerde.

Por qué el verificador de contraseñas se comporta como el del login aunque aquí
el usuario ya esté autenticado: el sujeto es el de la sesión, así que este
endpoint no puede usarse para averiguar si una cuenta existe. Pero la sesión
puede haber perdido a su usuario o haberlo desactivado entre la validación y la
consulta, y ese caso no debe responder más rápido que una contraseña incorrecta:
se verifica igualmente contra una cadena señuelo (misma razón que R3 en
`identity/login.py`). Nunca se registra la contraseña, ni su longitud, ni su hash.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Union
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.passwords import Argon2PasswordHasher
from melora.platform.errors import DatabaseUnavailableError

#: ADR-0006 §8. Una operación crítica exige `now() - reauth_at <= 5 min`.
REAUTH_MAX_AGE = timedelta(minutes=5)

_SELECT_PASSWORD_HASH_SQL = text(
    "SELECT password_hash, status FROM app_user WHERE id = :user_id"
)
# `revoked_at IS NULL`: una sesión revocada entre la validación y esta escritura
# no debe quedar "reautenticada". Con 0 filas afectadas el resultado es el
# mismo rechazo opaco que una contraseña incorrecta.
_UPDATE_REAUTH_AT_SQL = text(
    "UPDATE session SET reauth_at = :now WHERE id = :session_id AND user_id = :user_id "
    "AND revoked_at IS NULL"
)


def reauth_is_fresh(reauth_at: datetime | None, now: datetime) -> bool:
    """`True` si la sesión se reautenticó hace `REAUTH_MAX_AGE` o menos.

    `None` (nunca reautenticada) no es fresca. Un `reauth_at` en el futuro tampoco
    se acepta: solo puede ser un reloj desajustado o una fila manipulada, y en una
    guarda de seguridad la duda se resuelve cerrando.
    """
    if reauth_at is None:
        return False
    age = now - reauth_at
    return timedelta(0) <= age <= REAUTH_MAX_AGE


@dataclass(frozen=True, slots=True)
class Reauthenticated:
    reauthenticated_at: datetime


@dataclass(frozen=True, slots=True)
class ReauthRejected:
    """Único resultado de fallo: no dice si fue la contraseña, la cuenta o la sesión."""


ReauthResult = Union[Reauthenticated, ReauthRejected]


class ReauthService:
    """Verifica la contraseña de la cuenta de una sesión y sella `reauth_at`.

    Una instancia por proceso `api`. Comparte el `Argon2PasswordHasher` del
    `LoginService`: el semáforo de concurrencia solo limita la CPU de Argon2id si
    todo el proceso lo comparte.
    """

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
        # Calculada aquí y no en la primera petición, por lo mismo que en
        # `LoginService`: la primera reautenticación no puede pagar un hashing
        # extra que la distinga de las demás.
        self._decoy_hash: str = hasher.hash_sync(secrets.token_urlsafe(32))

    async def reauthenticate(
        self, *, user_id: UUID, session_id: UUID, password: str
    ) -> ReauthResult:
        try:
            return await self._reauthenticate(
                user_id=user_id, session_id=session_id, password=password
            )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo reautenticar: la base de datos no respondió."
            ) from exc

    async def _reauthenticate(
        self, *, user_id: UUID, session_id: UUID, password: str
    ) -> ReauthResult:
        async with self._engine.connect() as connection:
            row = (
                await connection.execute(_SELECT_PASSWORD_HASH_SQL, {"user_id": user_id})
            ).mappings().first()

        if row is None:
            await self._hasher.verify(password, self._decoy_hash)
            return ReauthRejected()

        password_matches = await self._hasher.verify(password, row["password_hash"])
        if not (password_matches and row["status"] == "active"):
            return ReauthRejected()

        now = self._now()
        async with self._engine.connect() as connection:
            async with connection.begin():
                updated = await connection.execute(
                    _UPDATE_REAUTH_AT_SQL,
                    {"now": now, "session_id": session_id, "user_id": user_id},
                )
        if updated.rowcount == 0:
            return ReauthRejected()
        return Reauthenticated(reauthenticated_at=now)

    async def aclose(self) -> None:
        """Libera el motor de base de datos. Uso: apagado del proceso y pruebas."""
        await self._engine.dispose()
