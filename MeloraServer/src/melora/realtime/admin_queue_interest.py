"""Registro de interés de admin en la cola de descargas (M24c-1b S2b, spec m24c-downloads §1.5/§1.6).

Dice qué sesiones esperan los eventos de la cola de admin. Lo anota `GET /admin/downloads/queue`
(sólo tras pasar el permiso `downloads.queue.read`) y lo consume el hub de admin.

Vive en la memoria de la instancia, igual que `ArtworkInterest`: se pierde al reiniciar y el
cliente lo recupera con su siguiente `GET` (cada 30 s). Cada anotación dura
`ADMIN_QUEUE_INTEREST_TTL_SECONDS`; no hay llamada de baja, caduca sola. Cambiar los permisos de
un usuario borra todas sus sesiones (`forget_user`): para volver a recibir hay que repetir el
`GET`, que vuelve a comprobar el permiso.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from uuid import UUID

ADMIN_QUEUE_INTEREST_TTL_SECONDS = 90.0


class AdminQueueInterest:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        ttl_seconds: float = ADMIN_QUEUE_INTEREST_TTL_SECONDS,
    ) -> None:
        self._clock = clock
        self._ttl_seconds = ttl_seconds
        #: `sesión -> (usuario, instante de caducidad)`.
        self._by_session: dict[UUID, tuple[UUID, float]] = {}

    def register(self, session_id: UUID, user_id: UUID) -> None:
        self._by_session[session_id] = (user_id, self._clock() + self._ttl_seconds)

    def sessions(self) -> dict[UUID, UUID]:
        """`sesión -> usuario` de las anotaciones vivas; poda las caducadas."""
        now = self._clock()
        expired = [session_id for session_id, (_, expires_at) in self._by_session.items() if expires_at <= now]
        for session_id in expired:
            del self._by_session[session_id]
        return {session_id: user_id for session_id, (user_id, _) in self._by_session.items()}

    def forget_user(self, user_id: UUID) -> None:
        owned = [session_id for session_id, (owner, _) in self._by_session.items() if owner == user_id]
        for session_id in owned:
            del self._by_session[session_id]

    def clear(self) -> None:
        self._by_session.clear()

    def forget_session(self, session_id: UUID) -> None:
        self._by_session.pop(session_id, None)
