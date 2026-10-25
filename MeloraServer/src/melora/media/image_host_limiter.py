"""Limitador de los hosts de imagen (m27-artwork [DA-5], S4b1).

De la instancia (la API es un único proceso, `api_entrypoint.py:124`), en
memoria. Es independiente del freno de 429 de YouTube Music y de los
limitadores de descargas: no los alimenta ni se alimenta de ellos.

- Cupos: 12 peticiones simultáneas, 8 reservadas para miniaturas y 4 para
  portadas (el paso 2 y el *fetch-through* comparten las 4). Son dos grupos
  separados: una clase no puede tomar los huecos de la otra.
- Ritmo: como mucho 20 peticiones por segundo entre todos los hosts.
- Freno por host: un 429, un 403 o un 5xx (lo avisa quien descarga con
  `report_throttled`) frena ese host 30 s, y se duplica en cada repetición
  hasta 10 min. Un host frenado no recibe cupos; no se espera a que se levante.
- `has_slot_now` y `try_acquire` no esperan nunca: la espera acotada de §1.9
  no espera si no hay hueco inmediato.

Este módulo no descarga ni sabe de `ImageFetcher`; lo cablean S4b2 y S5a.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from types import TracebackType
from typing import Final

THUMBNAIL_SLOTS: Final = 8
COVER_SLOTS: Final = 4
MAX_REQUESTS_PER_SECOND: Final = 20
BRAKE_BASE_SECONDS: Final = 30.0
BRAKE_CAP_SECONDS: Final = 600.0


class ImageSlotClass(StrEnum):
    THUMBNAIL = "thumbnail"
    COVER = "cover"


_SLOT_CAPS: Final = {
    ImageSlotClass.THUMBNAIL: THUMBNAIL_SLOTS,
    ImageSlotClass.COVER: COVER_SLOTS,
}


class ImageHostBrakedError(Exception):
    """El host está frenado por un 429/403/5xx reciente; no se le piden imágenes."""

    def __init__(self, host: str, retry_after_seconds: float) -> None:
        super().__init__(f"host de imagen frenado: {host} ({retry_after_seconds:.0f} s)")
        self.host = host
        self.retry_after_seconds = retry_after_seconds


@dataclass
class _HostBrake:
    consecutive_throttles: int = 0
    braked_until: float = 0.0


class ImageSlot:
    """Cupo tomado. Se libera una sola vez, con `release()` o saliendo del `async with`."""

    def __init__(self, limiter: ImageHostLimiter, slot_class: ImageSlotClass) -> None:
        self._limiter = limiter
        self._slot_class = slot_class
        self._is_released = False

    def release(self) -> None:
        if self._is_released:
            return
        self._is_released = True
        self._limiter._release(self._slot_class)

    async def __aenter__(self) -> ImageSlot:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


class ImageHostLimiter:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """`clock` devuelve segundos monótonos; ambos se inyectan en las pruebas."""
        self._clock = clock
        self._sleep = sleep
        self._in_use = {slot_class: 0 for slot_class in ImageSlotClass}
        self._released = asyncio.Condition()
        self._next_request_at = 0.0
        self._brakes: dict[str, _HostBrake] = {}
        self._notify_task: asyncio.Task[None] | None = None

    def has_slot_now(self, slot_class: ImageSlotClass, host: str) -> bool:
        """¿Saldría `try_acquire` bien ahora mismo? No toma nada ni espera."""
        return (
            self._remaining_brake(host) == 0.0
            and self._has_free_slot(slot_class)
            and self._clock() >= self._next_request_at
        )

    def try_acquire(self, slot_class: ImageSlotClass, host: str) -> ImageSlot | None:
        """Toma un cupo si lo hay ahora; si no, `None` sin esperar."""
        if not self.has_slot_now(slot_class, host):
            return None
        self._in_use[slot_class] += 1
        self._reserve_request_time()
        return ImageSlot(self, slot_class)

    async def acquire(self, slot_class: ImageSlotClass, host: str) -> ImageSlot:
        """Espera cupo y turno de ritmo. Un host frenado lanza `ImageHostBrakedError`.

        Si se cancela mientras espera, el cupo que ya tenía se libera.
        """
        self._raise_if_braked(host)
        async with self._released:
            await self._released.wait_for(lambda: self._has_free_slot(slot_class))
            self._in_use[slot_class] += 1
            wait_seconds = self._reserve_request_time()
        slot = ImageSlot(self, slot_class)
        try:
            if wait_seconds > 0:
                await self._sleep(wait_seconds)
            self._raise_if_braked(host)
        except BaseException:
            slot.release()
            raise
        return slot

    def report_throttled(self, host: str) -> None:
        """Un 429, 403 o 5xx de `host`: frena 30 s, el doble en cada repetición, hasta 10 min."""
        brake = self._brakes.setdefault(host, _HostBrake())
        seconds = min(BRAKE_BASE_SECONDS * 2**brake.consecutive_throttles, BRAKE_CAP_SECONDS)
        brake.consecutive_throttles += 1
        brake.braked_until = self._clock() + seconds

    def report_success(self, host: str) -> None:
        """Una respuesta buena reinicia la escalada, pero no levanta un freno vigente.

        Una petición que ya iba en vuelo cuando llegó el 429 puede terminar bien
        después; si reiniciara el freno, el siguiente 429 volvería a 30 s.
        """
        brake = self._brakes.get(host)
        if brake is not None and self._clock() >= brake.braked_until:
            del self._brakes[host]

    def _remaining_brake(self, host: str) -> float:
        brake = self._brakes.get(host)
        if brake is None:
            return 0.0
        return max(0.0, brake.braked_until - self._clock())

    def _raise_if_braked(self, host: str) -> None:
        remaining = self._remaining_brake(host)
        if remaining > 0.0:
            raise ImageHostBrakedError(host, remaining)

    def _has_free_slot(self, slot_class: ImageSlotClass) -> bool:
        return self._in_use[slot_class] < _SLOT_CAPS[slot_class]

    def _reserve_request_time(self) -> float:
        """Reserva el siguiente turno de ritmo y devuelve cuánto falta para él."""
        now = self._clock()
        start_at = max(now, self._next_request_at)
        self._next_request_at = start_at + 1.0 / MAX_REQUESTS_PER_SECOND
        return start_at - now

    def _release(self, slot_class: ImageSlotClass) -> None:
        self._in_use[slot_class] -= 1
        # `release` es síncrono (también se llama desde una cancelación): el aviso
        # a los que esperan cupo se programa en lugar de esperar el candado.
        # Sin bucle en marcha tampoco hay nadie esperando.
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._notify_task = loop.create_task(self._notify_waiters())

    async def _notify_waiters(self) -> None:
        async with self._released:
            self._released.notify_all()
