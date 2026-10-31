"""Reparto 20/80 y AIMD de las peticiones a Last.fm (M23a S4, spec m23a-signals §5.1, DM-14 y DM-15).

El núcleo (`TokenBucket`, `PacerCore`) es puro: sin base de datos y con reloj inyectable.
`LastFmPacer` lo une a la tasa `r` guardada en `lastfm_instance_state` y a un `asyncio.Lock`.

Sin espera por ficha: si no hay, el que llama cede el turno. Por el cerrojo sí esperan P0-P2, con tope.
Las cubetas arrancan vacías.
Todos los números son hipótesis de presupuesto interno (config, §11), no límites de Last.fm.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol


logger = logging.getLogger(__name__)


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
    rate_max: float = 2.0
    rate_floor: float = 0.2
    rate_increase: float = 0.05
    rate_increase_after: int = 300
    rate_decrease_factor: float = 0.5
    interactive_share: float = 0.2
    interactive_capacity: float = 2.0
    background_capacity: float = 4.0


# Tope de espera por el cerrojo de P0-P2: por encima del plazo total de una lectura (30 s, §5.2).
LOCK_WAIT_SECONDS = 45.0

# Los éxitos se anotan en lote para no escribir `lastfm_instance_state` en cada llamada (spec §5.1).
SUCCESS_FLUSH_EVERY = 20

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

    def refund(self) -> None:
        """Devuelve una ficha sin pasar de la capacidad."""
        self._tokens = min(self._capacity, self._tokens + 1.0)


class PacerCore:
    """Decide, sin esperar, si una petición de cierta clase puede salir ya."""

    def __init__(self, settings: PacerSettings, clock: Callable[[], float] = time.monotonic) -> None:
        self._settings = settings
        self._interactive = TokenBucket(settings.interactive_capacity, clock)
        self._background = TokenBucket(settings.background_capacity, clock)

    def acquire(self, priority: Priority, rate: float) -> TokenBucket | None:
        """Gasta una ficha y dice de qué cubeta salió (para devolverla); `None` si no hay."""
        share = self._settings.interactive_share
        self._interactive.refill(rate * share)
        self._background.refill(rate * (1.0 - share))
        if priority <= Priority.P1:
            # La interactiva primero; si se vacía, cae a la de fondo con el umbral de una ficha.
            if self._interactive.tokens >= 1.0:
                return self._spend(self._interactive)
            return self._spend_background(1.0)
        return self._spend_background(_BACKGROUND_THRESHOLD[priority])

    def try_acquire(self, priority: Priority, rate: float) -> bool:
        return self.acquire(priority, rate) is not None

    @staticmethod
    def _spend(bucket: TokenBucket) -> TokenBucket:
        bucket.spend()
        return bucket

    def _spend_background(self, threshold: float) -> TokenBucket | None:
        if self._background.tokens < threshold:
            return None
        return self._spend(self._background)


class Grant:
    """Resultado de pedir permiso. Verdadero si se concedió; la ficha se da por gastada salvo `release_unused`."""

    def __init__(self, bucket: TokenBucket | None) -> None:
        self._bucket = bucket
        self._granted = bucket is not None

    def __bool__(self) -> bool:
        return self._granted

    def release_unused(self) -> None:
        """El cuerpo no hizo ninguna petición: la ficha vuelve a la cubeta de la que salió (una sola vez)."""
        if self._bucket is not None:
            self._bucket.refund()
            self._bucket = None


class PacerStore(Protocol):
    async def read_rate(self) -> float: ...

    async def record_successes(self, count: int, settings: PacerSettings) -> None: ...


class LastFmPacer:
    """Único por worker. Una petición cada vez: quien obtiene permiso retiene el cerrojo hasta acabar."""

    def __init__(
        self,
        store: PacerStore,
        settings: PacerSettings,
        clock: Callable[[], float] = time.monotonic,
        lock_wait_seconds: float = LOCK_WAIT_SECONDS,
    ) -> None:
        self._store = store
        self._settings = settings
        self._core = PacerCore(settings, clock)
        self._lock = asyncio.Lock()
        self._lock_wait_seconds = lock_wait_seconds
        self._high_waiting = 0
        self._unflushed_successes = 0

    @asynccontextmanager
    async def permit(self, priority: Priority) -> AsyncIterator[Grant]:
        """Cede un `Grant` verdadero si la petición puede salir (y retiene el cerrojo en el cuerpo).

        P0-P2 esperan el cerrojo hasta `lock_wait_seconds` (entre ellas, por orden de llegada); P3-P5
        ceden al instante si está ocupado o si alguna de P0-P2 espera. La ficha se mira ya con el cerrojo
        en la mano, así que esperar nunca gasta ficha. Si el cuerpo acaba sin hacer ninguna petición (no
        había trabajo), debe llamar a `grant.release_unused()`; si no, se pierde presupuesto sin usarlo.
        """
        if not await self._take_lock(priority):
            yield Grant(None)
            return
        try:
            yield Grant(self._core.acquire(priority, await self._store.read_rate()))
        finally:
            self._lock.release()

    async def _take_lock(self, priority: Priority) -> bool:
        if priority > Priority.P2:
            if self._lock.locked() or self._high_waiting:
                return False
            await self._lock.acquire()  # libre y sin esperas: no llega a suspenderse
            return True
        self._high_waiting += 1
        try:
            async with asyncio.timeout(self._lock_wait_seconds):
                await self._lock.acquire()
            return True
        except TimeoutError:
            return False
        finally:
            self._high_waiting -= 1

    @asynccontextmanager
    async def exclusive(self) -> AsyncIterator[bool]:
        """El cerrojo sin gastar ficha (la sonda del disyuntor). Cede `False` si no se obtuvo a tiempo."""
        if not await self._take_lock(Priority.P2):
            yield False
            return
        try:
            yield True
        finally:
            self._lock.release()

    async def note_success(self) -> None:
        """Suma un éxito real de Last.fm; cada `SUCCESS_FLUSH_EVERY` los escribe de una vez.

        Es contabilidad: un fallo del almacén se registra y no tumba el turno de quien llama.
        Llamarlo después de aplicar el resultado, para no meter una transacción entre enviar y aplicar.
        """
        self._unflushed_successes += 1
        if self._unflushed_successes < SUCCESS_FLUSH_EVERY:
            return
        count, self._unflushed_successes = self._unflushed_successes, 0
        try:
            await self._store.record_successes(count, self._settings)
        except Exception as error:  # noqa: BLE001 - la llamada ya salió y está aplicada
            logger.error("lastfm.pacer_successes_failed (%s)", type(error).__name__)
