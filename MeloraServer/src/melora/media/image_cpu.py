"""Ejecutor acotado `image_cpu` (m27-artwork [DA-7], auditoria M4).

Toda operacion de Pillow corre aqui y nunca en el bucle de eventos. El tope de
hilos es un semaforo sobre `asyncio.to_thread`: el decodificador vive en el
proceso de la API, asi que el numero de imagenes en vuelo tiene que estar
acotado por construccion y no por la buena voluntad de quien llame.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Final

IMAGE_CPU_THREADS: Final = 4


class ImageCpuBusyError(Exception):
    """No hubo hueco en `image_cpu` dentro de la espera máxima (M6)."""


class ImageCpu:
    def __init__(self, threads: int = IMAGE_CPU_THREADS) -> None:
        if threads < 1:
            raise ValueError("image_cpu necesita al menos un hilo")
        self._slots = asyncio.Semaphore(threads)

    async def run[**P, R](self, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        async with self._slots:
            return await asyncio.to_thread(function, *args, **kwargs)

    async def run_within[**P, R](
        self, wait_seconds: float, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs
    ) -> R:
        """Como `run`, pero espera **hueco** como mucho `wait_seconds`; la espera, no el trabajo.

        Un `wait_for` alrededor de `run` cancelaría a quien espera mientras el hilo sigue
        trabajando y liberaría el cupo antes de tiempo.
        """
        try:
            await asyncio.wait_for(self._slots.acquire(), wait_seconds)
        except TimeoutError as error:
            raise ImageCpuBusyError from error
        try:
            return await asyncio.to_thread(function, *args, **kwargs)
        finally:
            self._slots.release()
