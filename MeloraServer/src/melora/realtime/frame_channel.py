"""Buzón de una trama entre la tarea que produce el stream y quien lo lee (M19 S9b).

El productor sólo avanza cuando el lector pide la siguiente trama (`get`), así
que un lector parado no hace que se acumule nada. A cambio, el productor puede
estar parado en `wait_until_wanted` indefinidamente: por eso quien gobierna el
ciclo de vida cancela al productor desde fuera y cierra el buzón con
`close_with`, sin depender de que nadie lea.
"""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Generic, TypeVar

Frame = TypeVar("Frame")


class FrameChannel(Generic[Frame]):
    def __init__(self) -> None:
        self._pending: deque[Frame] = deque()
        self._closed = False
        self._wanted = False
        self._changed = asyncio.Condition()

    async def wait_until_wanted(self) -> None:
        async with self._changed:
            await self._changed.wait_for(lambda: self._wanted)

    async def put(self, frame: Frame) -> None:
        async with self._changed:
            self._pending.append(frame)
            self._wanted = False
            self._changed.notify_all()

    async def get(self) -> Frame | None:
        """La siguiente trama, o `None` si el buzón se cerró y está vacío."""
        async with self._changed:
            if not self._pending and not self._closed:
                self._wanted = True
                self._changed.notify_all()
            await self._changed.wait_for(lambda: bool(self._pending) or self._closed)
            return self._pending.popleft() if self._pending else None

    async def close_with(self, final: Frame | None) -> None:
        """Cierra. Con `final`, lo pendiente se descarta (el lector va por detrás
        y el cliente rehace el estado al reconectar) y `final` es lo último."""
        async with self._changed:
            if final is not None:
                self._pending.clear()
                self._pending.append(final)
            self._closed = True
            self._changed.notify_all()
