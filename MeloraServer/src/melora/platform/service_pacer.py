"""Limitador de ritmo por servicio externo, dentro de un proceso.

Cada servicio tiene su propio `ServicePacer`: espacia las peticiones a un minimo de
`min_interval_seconds` y deja aplazar la siguiente cuando el servicio pide esperar
(`Retry-After`). El reloj y la espera se inyectan para que las pruebas no duerman.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

#: Una peticion por segundo y proceso, el ritmo que piden los servicios de MusicBrainz y ListenBrainz.
DEFAULT_MIN_INTERVAL_SECONDS = 1.0
#: Tope al aplazamiento pedido por el servicio, para que un `Retry-After` absurdo no pare la cola.
MAX_DEFERRAL_SECONDS = 120.0


class ServicePacer:
    def __init__(
        self,
        *,
        min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS,
        max_deferral_seconds: float = MAX_DEFERRAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._min_interval_seconds = min_interval_seconds
        self._max_deferral_seconds = max_deferral_seconds
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._next_allowed_at = float("-inf")

    async def wait_turn(self) -> None:
        """Espera hasta que toque pedir y reserva el siguiente hueco."""
        async with self._lock:
            # Se recalcula tras dormir: un `defer()` llegado durante la espera la alarga.
            while (delay := self._next_allowed_at - self._clock()) > 0:
                await self._sleep(delay)
            self._next_allowed_at = max(self._clock(), self._next_allowed_at) + self._min_interval_seconds

    def defer(self, seconds: float) -> None:
        """Aplaza la siguiente peticion al menos `seconds` (con tope); nunca adelanta una ya aplazada."""
        bounded = min(max(seconds, 0.0), self._max_deferral_seconds)
        self._next_allowed_at = max(self._next_allowed_at, self._clock() + bounded)
