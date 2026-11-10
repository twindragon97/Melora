"""Hub de admin de la cola de descargas (M24c-1b S2b, spec m24c-downloads §1.4).

Uno por proceso. Los disparadores llaman a `mark_dirty()`; la tarea relee la cola como mucho una
vez por segundo y, si el cuerpo cambió respecto al último enviado, entrega
`admin.downloads_queue.changed` a las sesiones que registraron interés (`AdminQueueInterest`).
Quién recibe lo decide `deliver`, que solo debe entregar a los streams de esa sesión y de ese usuario.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from collections.abc import Awaitable, Callable

from melora.acquisition.admin_queue import AdminQueueSnapshot, admin_queue_body
from melora.realtime.admin_queue_interest import AdminQueueInterest
from melora.realtime.hub import Clock, HubEvent, Jitter, Sleep, retry_delay

logger = logging.getLogger(__name__)

ADMIN_DOWNLOADS_QUEUE_CHANGED = "admin.downloads_queue.changed"
ADMIN_QUEUE_MIN_INTERVAL_SECONDS = 1.0

_VOLATILE_KEY = "generated_at"


def _comparable(body: dict[str, object]) -> dict[str, object]:
    """El cuerpo sin la hora de lectura: dos lecturas con las mismas cifras no son un cambio."""
    return {key: value for key, value in body.items() if key != _VOLATILE_KEY}


def _log_unexpected_death(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error(
            "La tarea del hub de admin murió inesperadamente (%s)", type(exc).__name__, exc_info=exc
        )


class AdminQueueHub:
    def __init__(
        self,
        read: Callable[[], Awaitable[AdminQueueSnapshot]],
        interest: AdminQueueInterest,
        deliver: Callable[[uuid.UUID, uuid.UUID, HubEvent], None],
        *,
        clock: Clock = time.monotonic,
        sleep: Sleep = asyncio.sleep,
        jitter: Jitter = random.random,
        min_interval_seconds: float = ADMIN_QUEUE_MIN_INTERVAL_SECONDS,
    ) -> None:
        self._read = read
        self._interest = interest
        self._deliver = deliver
        self._clock = clock
        self._sleep = sleep
        self._jitter = jitter
        self._min_interval_seconds = min_interval_seconds
        self._last_sent: dict[str, object] | None = None
        self._last_read_at: float | None = None
        self._dirty = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="realtime-admin-queue-hub")
        self._task.add_done_callback(_log_unexpected_death)

    def mark_dirty(self) -> None:
        self._dirty.set()

    def cancel(self) -> asyncio.Task[None]:
        """Pide parar la tarea y la devuelve para que quien cierre pueda esperarla."""
        self._task.cancel()
        return self._task

    async def _run(self) -> None:
        failures = 0
        while True:
            await self._dirty.wait()
            if self._last_read_at is not None:
                remaining = self._last_read_at + self._min_interval_seconds - self._clock()
                if remaining > 0:
                    await self._sleep(remaining)
            # Se limpia justo antes de releer: un cambio que llegue durante la lectura vuelve a
            # marcar y produce otra lectura al vencer la ventana (nunca se pierde).
            self._dirty.clear()
            if not self._interest.sessions():
                # Sin interés nadie ve lo que pasa: el próximo interesado parte de un GET propio, y un
                # cuerpo igual al último enviado antes del hueco podría ser distinto de lo que vio.
                self._last_sent = None
                continue
            self._last_read_at = self._clock()
            try:
                snapshot = await self._read()
            except Exception as exc:
                failures += 1
                logger.warning("Lectura del hub de admin fallida (%s)", type(exc).__name__)
                self._dirty.set()
                await self._sleep(retry_delay(failures, self._jitter))
                continue
            failures = 0
            try:
                self._announce(snapshot)
            except Exception as exc:
                logger.warning("Anuncio del hub de admin fallido (%s)", type(exc).__name__)

    def _announce(self, snapshot: AdminQueueSnapshot) -> None:
        body = admin_queue_body(snapshot)
        comparable = _comparable(body)
        if comparable == self._last_sent:
            return
        # Los destinatarios se piden aquí, después de leer: un `forget_user` que llegó durante la
        # lectura debe surtir efecto.
        recipients = self._interest.sessions()
        if not recipients:
            return
        # Hay un solo «último enviado» para todos: una sesión que se anota después no recibe el cuerpo
        # actual hasta el próximo cambio, y es aceptable porque acaba de hacer su `GET`.
        self._last_sent = comparable
        event = HubEvent(type=ADMIN_DOWNLOADS_QUEUE_CHANGED, data=body)
        for session_id, user_id in recipients.items():
            try:
                self._deliver(session_id, user_id, event)
            except Exception as exc:
                # Un destinatario que falla no debe privar de la entrega a los demás.
                logger.warning("Entrega del hub de admin fallida (%s)", type(exc).__name__)
