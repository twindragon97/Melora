"""¿Sigue viva la sesión a la que está ligado un ticket? (ADR-0006 §9.2).

Distinto de `identity/session_validation.py:SessionValidator`: aquel valida un
access token y busca por su hash; el ticket no lleva access token, lleva un
`session_id`. "Viva" es la misma condición única de todo el servidor
(M4 §2.1): sin `revoked_at`, sin haber llegado a `expires_at`, y con la cuenta
`active`. Cerrar sesión o desactivar al usuario corta así la reproducción.

Se consulta la base en cada petición, sin caché: la garantía de ADR-0006 §9.2
es "menos de un segundo", y una caché con TTL la rompería.

El `sub` del ticket se compara con el dueño de la sesión: un ticket cuyo
`sid` es de otro usuario no es de nadie. El resultado es el mismo
`SESSION_NOT_ALIVE`, para que no se distinga "no existe" de "no es tuya".
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.media.ticket import (
    SESSION_NOT_ALIVE,
    MediaTicketClaims,
    MediaTicketRejected,
    MediaTicketVerification,
)
from melora.platform.errors import DatabaseUnavailableError

_SELECT_SESSION_LIVENESS_SQL = text(
    "SELECT s.user_id, s.revoked_at, s.expires_at, u.status "
    "FROM session s JOIN app_user u ON u.id = s.user_id "
    "WHERE s.id = :session_id"
)


class MediaSessionLiveness:
    """Comprueba contra `session` que el `sid` de un ticket sigue activo.

    Una instancia por proceso `api`, con su propio motor (mismo patrón que
    `SessionValidator`).
    """

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def aclose(self) -> None:
        """Libera el motor de base de datos. Uso: apagado del proceso y pruebas."""
        await self._engine.dispose()

    async def require_alive(self, claims: MediaTicketClaims) -> MediaTicketVerification:
        """Devuelve los mismos `claims` si la sesión vive, o `SESSION_NOT_ALIVE`.

        Una base que no responde levanta `DatabaseUnavailableError`, no un
        rechazo: no saber no es lo mismo que "la sesión murió", y el
        cliente no debe tirar su sesión por un fallo del servidor.
        """
        try:
            async with self._engine.connect() as connection:
                row = (
                    await connection.execute(
                        _SELECT_SESSION_LIVENESS_SQL, {"session_id": claims.session_id}
                    )
                ).mappings().first()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo comprobar la sesión del ticket: la base de datos no respondió."
            ) from exc

        if row is None or row["user_id"] != claims.user_id:
            return MediaTicketRejected(SESSION_NOT_ALIVE)
        if row["revoked_at"] is not None or self._now() >= row["expires_at"]:
            return MediaTicketRejected(SESSION_NOT_ALIVE)
        if row["status"] != "active":
            return MediaTicketRejected(SESSION_NOT_ALIVE)
        return claims
