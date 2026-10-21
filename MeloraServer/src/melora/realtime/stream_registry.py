"""Límites de streams de `GET /api/v1/events` (M19 S9b, spec m19 §1.6).

- 1 stream por sesión: el nuevo desplaza al viejo (`superseded`), sin `503`.
- 4 por usuario y 200 por proceso; superados, `503` + `Retry-After: 10`.

Orden exacto: los recuentos se hacen **sin** el stream de la misma sesión (que
va a ser desplazado y ya no cuenta); si algún límite se supera se rechaza sin
tocar al viejo, y sólo si cabe se desplaza al viejo y se registra el nuevo.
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
    """El sitio de un stream en el registro. `release` es idempotente."""

    def __init__(self, registry: StreamRegistry, session_id: uuid.UUID, user_id: uuid.UUID):
        self._registry = registry
        self.session_id = session_id
        self.user_id = user_id
        #: Se activa cuando un stream más nuevo de la misma sesión lo desplaza.
        self.superseded = asyncio.Event()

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
        self._by_session: dict[uuid.UUID, StreamTicket] = {}

    def __len__(self) -> int:
        return len(self._by_session)

    def admit(self, session_id: uuid.UUID, user_id: uuid.UUID) -> StreamTicket:
        others = [t for sid, t in self._by_session.items() if sid != session_id]
        if sum(1 for t in others if t.user_id == user_id) >= self._max_per_user:
            raise EventStreamUnavailableError("límite de streams por usuario")
        if len(others) >= self._max_per_process:
            raise EventStreamUnavailableError("límite de streams por proceso")
        previous = self._by_session.get(session_id)
        if previous is not None:
            previous.superseded.set()
        ticket = StreamTicket(self, session_id, user_id)
        self._by_session[session_id] = ticket
        return ticket

    def _remove(self, ticket: StreamTicket) -> None:
        if self._by_session.get(ticket.session_id) is ticket:
            del self._by_session[ticket.session_id]
