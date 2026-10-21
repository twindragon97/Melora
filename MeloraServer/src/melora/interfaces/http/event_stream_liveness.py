"""¿Sigue valiendo la sesión de un stream de eventos? (M19 S9a, spec m19 §1.6).

Mismo patrón que `media/session_liveness.py:MediaSessionLiveness` (busca por
`session_id`, no por access token: el stream sobrevive a la renovación del
token hasta su propio plazo) y la misma consulta. Distinto permiso: aquí hace
falta `downloads.request`, el de `GET /me/downloads`.

Viva es la condición única del servidor: sin `revoked_at`, sin haber llegado a
`expires_at`, cuenta `active`, y además el permiso de descargas efectivo. Se
consulta la base en cada revalidación, sin caché.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permissions import Permission
from melora.media.session_liveness import SELECT_SESSION_LIVENESS_SQL, effective_permissions
from melora.platform.errors import DatabaseUnavailableError


class EventStreamLiveness:
    """Una instancia por proceso `api`; comparte el motor de la aplicación, que
    cierra quien lo creó."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        clock: Callable[[], datetime] | None = None,
        touch_last_seen: Callable[[uuid.UUID], Awaitable[None]] | None = None,
    ) -> None:
        self._engine = engine
        # `SessionValidator.touch_last_seen`: ya estrangulado por sesión y que no
        # propaga fallos. Sin esto `last_seen_at` no se movería mientras dura el
        # stream (R12-B1 / A12-H3).
        self._touch_last_seen = touch_last_seen
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def is_alive(self, session_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        try:
            async with self._engine.connect() as connection:
                rows = (
                    await connection.execute(
                        SELECT_SESSION_LIVENESS_SQL, {"session_id": session_id}
                    )
                ).mappings().all()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo comprobar la sesión del stream: la base de datos no respondió."
            ) from exc

        if not rows:
            return False
        row = rows[0]
        if row["user_id"] != user_id:
            return False
        if row["revoked_at"] is not None or self._now() >= row["expires_at"]:
            return False
        if row["status"] != "active":
            return False
        if Permission.DOWNLOADS_REQUEST not in effective_permissions(rows):
            return False
        if self._touch_last_seen is not None:
            await self._touch_last_seen(session_id)
        return True
