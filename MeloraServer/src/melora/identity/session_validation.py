"""Validación de sesión (M4 §3.2): comprobación de estado y expiración.

Domain puro (ADR-0010 §1.4): nada de FastAPI/Starlette/Pydantic aquí. La
capa HTTP (`interfaces/http/authentication.py`) traduce el resultado a un
`401 problem+json` concreto, o deja pasar la petición con una
`AuthenticatedSession`.

"Viva" es una sola condición en todo el servidor (M4 §2.1):
`revoked_at IS NULL AND now() < expires_at`. Los seis rechazos de esta
comprobación, en el orden fijado por la especificación:

1. Cabecera ausente o mal formada -- se decide en `authentication.py`, antes
   de llegar aquí: sin token no hay nada que consultar.
2. Ningún `session` con ese hash de token -> `TOKEN_INVALID`.
3. `access_token_expires_at` ya pasado -> `TOKEN_EXPIRED`. Distinto de
   `TOKEN_INVALID` a propósito: el interceptor del cliente (M4 §8.2) necesita
   saber si merece la pena refrescar, y quien recibe la respuesta ya tenía el
   token, así que no es una fuga.
4. `session.revoked_at IS NOT NULL` -> `SESSION_REVOKED`.
5. `now() >= session.expires_at` (sesión entera caducada, no solo el access
   token) -> `SESSION_REVOKED`.
6. `app_user.status != 'active'` -> `ACCOUNT_DISABLED` (M24a-2: antes
   `SESSION_REVOKED`; se comprueba antes que 4 y 5). **Esta es la deuda 1**
   de M3: sin ella, desactivar una cuenta no desconecta su sesión hasta que
   el access token caduque solo, que es el hallazgo que la auditoría de
   seguridad de M3 verificó.

Revocación y caducidad de la sesión comparten `SESSION_REVOKED`: el cliente
hace lo mismo con las dos y distinguirlas no le sirve. La cuenta desactivada
tiene su propio `code` para que la app pueda decir "tu cuenta fue
desactivada"; solo se revela a quien presenta un token que casa con una
sesión real (un token desconocido sigue siendo `TOKEN_INVALID`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Union
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.login import hash_access_token
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

TOKEN_MISSING = "auth.token_missing"
TOKEN_INVALID = "auth.token_invalid"
TOKEN_EXPIRED = "auth.token_expired"
SESSION_REVOKED = "auth.session_revoked"
ACCOUNT_DISABLED = "auth.account_disabled"

_SELECT_SESSION_BY_ACCESS_TOKEN_SQL = text(
    "SELECT s.id AS session_id, s.user_id, s.access_token_expires_at, "
    "s.revoked_at, s.expires_at, s.remember_device, s.reauth_at, u.role, u.status "
    "FROM session s JOIN app_user u ON u.id = s.user_id "
    "WHERE s.access_token_hash = :access_token_hash"
)

# `last_seen_at < :threshold`, no `<=`: a igualdad exacta (el mismo instante
# ya escrito por una petición concurrente) no hace falta repetir la
# escritura (§3.4).
_TOUCH_LAST_SEEN_SQL = text(
    "UPDATE session SET last_seen_at = :now "
    "WHERE id = :id AND last_seen_at < :threshold"
)


@dataclass(frozen=True, slots=True)
class AuthenticatedSession:
    """Lo único que devuelve una sesión válida (M4 §3.1).

    `role` se lee para poder incluirlo en un futuro `403` (M5) y **no** se
    compara contra cadenas aquí (ADR-0006 §1: la comprobación nunca compara
    nombres de rol) ni viaja al cliente (§1.1). M4 no autoriza nada.
    """

    user_id: UUID
    session_id: UUID
    role: str
    remember_device: bool
    #: Cuándo introdujo la contraseña por última vez (`POST /auth/reauth`);
    #: `None` si nunca. Solo lo lee la guarda de operaciones críticas.
    reauth_at: datetime | None = None
    #: Hasta cuándo vale el access token con el que se autenticó esta petición.
    #: Lo lee `GET /events` para cerrar el stream a esa hora; ninguna otra ruta
    #: lo necesita.
    access_token_expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SessionRejected:
    """Un intento de validación que no produce una sesión autenticada."""

    code: str


SessionValidationResult = Union[AuthenticatedSession, SessionRejected]


class SessionValidator:
    """Valida un access token opaco contra `session` y actualiza `last_seen_at`.

    Una instancia por proceso `api`, con su propio motor de base de datos
    (mismo patrón que `identity/login.py:LoginService`): el estrangulamiento
    de `last_seen_at` solo es una propiedad real del proceso si toda petición
    lo comparte.
    """

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        last_seen_throttle_seconds: int,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._last_seen_throttle_seconds = last_seen_throttle_seconds
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def aclose(self) -> None:
        """Libera el motor de base de datos. Uso: apagado del proceso y pruebas."""
        await self._engine.dispose()

    async def validate(self, access_token: str) -> SessionValidationResult:
        """Punto de entrada único. Nunca decide sin haber consultado la base."""
        try:
            return await self._validate(access_token)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo validar la sesión: la base de datos no respondió."
            ) from exc

    async def _validate(self, access_token: str) -> SessionValidationResult:
        token_hash = hash_access_token(access_token)
        async with self._engine.connect() as connection:
            row = (
                await connection.execute(
                    _SELECT_SESSION_BY_ACCESS_TOKEN_SQL, {"access_token_hash": token_hash}
                )
            ).mappings().first()

        if row is None:
            return SessionRejected(TOKEN_INVALID)

        now = self._now()
        if now >= row["access_token_expires_at"]:
            return SessionRejected(TOKEN_EXPIRED)
        if row["status"] != "active":
            # Deuda 1 (M3 -> M4 §3.2): comprobar el estado de la cuenta, no
            # solo la caducidad y la revocación de la sesión. Va antes que la
            # revocación porque desactivar una cuenta también revoca sus
            # sesiones y el mensaje útil es el de la cuenta. El token ya casó
            # con una fila de `session`: quien llega aquí lo tenía, así que no
            # se revela nada a quien presente un token falso (ese sale por
            # `TOKEN_INVALID` arriba).
            return SessionRejected(ACCOUNT_DISABLED)
        if row["revoked_at"] is not None:
            return SessionRejected(SESSION_REVOKED)
        if now >= row["expires_at"]:
            return SessionRejected(SESSION_REVOKED)

        return AuthenticatedSession(
            user_id=row["user_id"],
            session_id=row["session_id"],
            role=row["role"],
            remember_device=row["remember_device"],
            reauth_at=row["reauth_at"],
            access_token_expires_at=row["access_token_expires_at"],
        )

    async def touch_last_seen(self, session_id: UUID) -> None:
        """§3.4: como mucho una escritura cada `last_seen_throttle_seconds` por sesión.

        Pensado para lanzarse **después** de responder (`BackgroundTasks` en
        `authentication.py`), así que un fallo aquí nunca debe propagarse: el
        cliente ya recibió su respuesta, y la siguiente petición lo vuelve a
        intentar sola.
        """
        now = self._now()
        threshold = now - timedelta(seconds=self._last_seen_throttle_seconds)
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(
                        _TOUCH_LAST_SEEN_SQL,
                        {"id": session_id, "now": now, "threshold": threshold},
                    )
        except (OSError, SQLAlchemyError) as exc:
            # Sólo el tipo: ni el `session_id` ni la traza, cuyo mensaje
            # (SQLAlchemy) arrastra los parámetros de la consulta (A-S9-1).
            logger.warning(
                "session.touch_last_seen: no se pudo actualizar last_seen_at (%s)",
                type(exc).__name__,
            )
