"""Límites de streams de `GET /api/v1/events` (M19 S9b/S9d, spec m19 §1.6).

- 1 stream gobernado por sesión: el nuevo desplaza al viejo (`superseded`).
- 4 por usuario y 200 por proceso; superados, `503` + `Retry-After: 10`. La
  conexión actual de la sesión que reconecta no cuenta, así que el tope real
  es 4+1 y 200+1.

Los límites cuentan **conexiones**, no streams gobernados (R13-M2): un stream
desplazado o cerrado por el gobernador sigue siendo una conexión abierta, con su
foto en el búfer, hasta que su respuesta termina de verdad. Por eso cada sitio se
libera solo al salir la dependencia de la ruta, y repetir el desplazamiento con
un cliente que no lee acumula conexiones hasta topar con el límite.
"""

from __future__ import annotations

import asyncio
import uuid

MAX_STREAMS_PER_USER = 4
MAX_STREAMS_PER_PROCESS = 200
RETRY_AFTER_SECONDS = 10


class EventStreamUnavailableError(Exception):
    """No hay stream que dar ahora (límites superados o sin registro de hubs).
    Se contesta `503` con `Retry-After`."""


class StreamTicket:
    """El sitio de una conexión en el registro. `release` es idempotente."""

    def __init__(self, registry: StreamRegistry, session_id: uuid.UUID, user_id: uuid.UUID):
        self._registry = registry
        self.session_id = session_id
        self.user_id = user_id
        #: Se activa cuando un stream más nuevo de la misma sesión lo desplaza.
        self.superseded = asyncio.Event()
        #: Se activa cuando un cambio de cuenta (desactivación, permisos, sesión revocada) exige
        #: cerrar el stream ya, sin esperar a la revalidación periódica (ADR-0039 §7, B4).
        self.account_closed = asyncio.Event()

    def release(self) -> None:
        self._registry._remove(self)


class StreamRegistry:
    def __init__(
        self,
        *,
        max_per_user: int = MAX_STREAMS_PER_USER,
        max_per_process: int = MAX_STREAMS_PER_PROCESS,
    ) -> None:
        self._max_per_user = max_per_user
        self._max_per_process = max_per_process
        self._live: set[StreamTicket] = set()
        self._current_by_session: dict[uuid.UUID, StreamTicket] = {}

    def __len__(self) -> int:
        return len(self._live)

    def admit(self, session_id: uuid.UUID, user_id: uuid.UUID) -> StreamTicket:
        previous = self._current_by_session.get(session_id)
        # La conexión actual de esta sesión es la que va a ser desplazada: no
        # cuenta, para que el primer desplazamiento siempre quepa (quizá esté
        # medio abierta). Los ya desplazados sin terminar sí cuentan, así que un
        # usuario nunca pasa de `max_per_user` + 1 conexiones vivas.
        user_connections = sum(
            1 for t in self._live if t.user_id == user_id and t is not previous
        )
        if user_connections >= self._max_per_user:
            raise EventStreamUnavailableError("límite de streams por usuario")
        process_connections = len(self._live) - (previous is not None)
        if process_connections >= self._max_per_process:
            raise EventStreamUnavailableError("límite de streams por proceso")
        if previous is not None:
            previous.superseded.set()
        ticket = StreamTicket(self, session_id, user_id)
        self._live.add(ticket)
        self._current_by_session[session_id] = ticket
        return ticket

    def close_user_streams(self, user_id: uuid.UUID) -> int:
        """Pide cerrar todos los streams vivos del usuario. Sin streams, no hace nada."""
        closed = [t for t in self._live if t.user_id == user_id]
        for ticket in closed:
            ticket.account_closed.set()
        return len(closed)

    def close_session_streams(self, user_id: uuid.UUID, session_id: uuid.UUID) -> int:
        """Pide cerrar los streams de una sesión. Se exige también el usuario: un aviso no
        autenticado con el `session_id` de otro usuario no cierra nada ajeno."""
        closed = [t for t in self._live if t.session_id == session_id and t.user_id == user_id]
        for ticket in closed:
            ticket.account_closed.set()
        return len(closed)

    def _remove(self, ticket: StreamTicket) -> None:
        self._live.discard(ticket)
        if self._current_by_session.get(ticket.session_id) is ticket:
            del self._current_by_session[ticket.session_id]
