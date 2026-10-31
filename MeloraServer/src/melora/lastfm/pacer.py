"""Reparto 20/80 y AIMD de las peticiones a Last.fm (M23a S4, spec m23a-signals §5.1, DM-14 y DM-15).

El núcleo (`TokenBucket`, `PacerCore`, `rate_after_*`) es puro: sin base de datos y con reloj inyectable.
`LastFmPacer` lo une a la tasa `r` guardada en `lastfm_instance_state` y a un `asyncio.Lock`.

Sin espera: si no hay ficha, el que llama cede el turno. Las cubetas arrancan vacías.
Todos los números son hipótesis de presupuesto interno (config, §11), no límites de Last.fm.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol


class Priority(IntEnum):
    """P0 y P1 son interactivas (sondeo de vinculación, love); P2-P5 son de fondo."""

    P0 = 0
    P1 = 1
    P2 = 2
    P3 = 3
    P4 = 4
    P5 = 5


@dataclass(frozen=True)
class PacerSettings:
    rate_start: float = 1.0
    rate_max: float = 2.0
    rate_floor: float = 0.2
    rate_increase: float = 0.05
    rate_increase_after: int = 300
    rate_decrease_factor: float = 0.5
    interactive_share: float = 0.2
    interactive_capacity: float = 2.0
    background_capacity: float = 4.0


# Fichas que debe haber para que cada clase de fondo pueda gastar una (DM-15).
_BACKGROUND_THRESHOLD = {Priority.P2: 1.0, Priority.P3: 2.0, Priority.P4: 3.0, Priority.P5: 4.0}


class TokenBucket:
    """Cubeta que arranca vacía y se llena a la tasa que se le pase en cada `refill`."""

    def __init__(self, capacity: float, clock: Callable[[], float]) -> None:
        self._capacity = capacity
        self._clock = clock
        self._tokens = 0.0
        self._last = clock()

    @property
    def tokens(self) -> float:
        return self._tokens

    def refill(self, fill_rate: float) -> None:
        now = self._clock()
        elapsed = max(0.0, now - self._last)
        self._last = now
        self._tokens = min(self._capacity, self._tokens + elapsed * fill_rate)

    def spend(self) -> None:
        self._tokens -= 1.0


class PacerCore:
    """Decide, sin esperar, si una petición de cierta clase puede salir ya."""

    def __init__(self, settings: PacerSettings, clock: Callable[[], float] = time.monotonic) -> None:
        self._settings = settings
        self._interactive = TokenBucket(settings.interactive_capacity, clock)
        self._background = TokenBucket(settings.background_capacity, clock)

    def try_acquire(self, priority: Priority, rate: float) -> bool:
        share = self._settings.interactive_share
        self._interactive.refill(rate * share)
        self._background.refill(rate * (1.0 - share))
        if priority <= Priority.P1:
            # La interactiva primero; si se vacía, cae a la de fondo con el umbral de una ficha.
            if self._interactive.tokens >= 1.0:
                self._interactive.spend()
                return True
            return self._try_background(1.0)
        return self._try_background(_BACKGROUND_THRESHOLD[priority])

    def _try_background(self, threshold: float) -> bool:
        if self._background.tokens < threshold:
            return False
        self._background.spend()
        return True


def rate_after_successes(
    rate: float, streak: int, successes: int, settings: PacerSettings
) -> tuple[float, int]:
    """Cada `rate_increase_after` éxitos consecutivos suma `rate_increase`, hasta `rate_max`."""
    total = streak + successes
    steps, remainder = divmod(total, settings.rate_increase_after)
    return min(settings.rate_max, rate + steps * settings.rate_increase), remainder


def rate_after_rate_limit(rate: float, settings: PacerSettings) -> tuple[float, int]:
    """Un 29 de cualquier proceso divide la tasa (con suelo) y reinicia la racha."""
    return max(settings.rate_floor, rate * settings.rate_decrease_factor), 0


class PacerStore(Protocol):
    async def read_rate(self) -> float: ...

    async def record_successes(self, count: int, settings: PacerSettings) -> None: ...

    async def record_rate_limit(self, settings: PacerSettings) -> None: ...


class LastFmPacer:
    """Único por worker. Una petición cada vez: quien obtiene permiso retiene el cerrojo hasta acabar."""

    def __init__(
        self,
        store: PacerStore,
        settings: PacerSettings,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._settings = settings
        self._core = PacerCore(settings, clock)
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def permit(self, priority: Priority) -> AsyncIterator[bool]:
        """Cede `True` si la petición puede salir (y retiene el cerrojo en el cuerpo); `False` si no."""
        if self._lock.locked():
            yield False
            return
        async with self._lock:
            granted = self._core.try_acquire(priority, await self._store.read_rate())
            yield granted

    async def record_successes(self, count: int) -> None:
        await self._store.record_successes(count, self._settings)

    async def record_rate_limit(self) -> None:
        await self._store.record_rate_limit(self._settings)
