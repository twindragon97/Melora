"""Ejecutor acotado `image_cpu` (m27-artwork [DA-7], auditoria M4).

Toda operacion de Pillow corre aqui y nunca en el bucle de eventos. El tope de
hilos es un semaforo: el decodificador vive en el proceso de la API, asi que el
numero de imagenes en vuelo tiene que estar acotado por construccion y no por la
buena voluntad de quien llame.

El cupo se libera cuando el **hilo** termina, no cuando termina quien espera:
cancelar al que espera no para a Pillow, y liberar entonces dejaria correr mas
de `threads` operaciones a la vez (R-L4).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Final

IMAGE_CPU_THREADS: Final = 4


class ImageCpuBusyError(Exception):
    """No hubo hueco en `image_cpu` dentro de la espera máxima (M6)."""


class ImageCpu:
    def __init__(self, threads: int = IMAGE_CPU_THREADS) -> None:
        if threads < 1:
            raise ValueError("image_cpu necesita al menos un hilo")
        self._slots = asyncio.Semaphore(threads)
        self._executor = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="image_cpu")

    async def run[**P, R](self, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        await self._slots.acquire()
        return await self._run_holding_slot(function, *args, **kwargs)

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
        return await self._run_holding_slot(function, *args, **kwargs)

    async def _run_holding_slot[**P, R](
        self, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs
    ) -> R:
        """Ejecuta con el cupo ya tomado y lo suelta cuando el hilo acaba de verdad."""
        loop = asyncio.get_running_loop()

        def release_from_any_thread(_finished: Future[R]) -> None:
            # El bucle puede haberse cerrado ya al apagar; entonces no hay a quién liberar.
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._slots.release)

        try:
            work = self._executor.submit(function, *args, **kwargs)
        except BaseException:
            self._slots.release()
            raise
        # El callback salta al terminar el hilo, o al cancelarse antes de empezar;
        # cancelar al que espera no lo adelanta si el hilo ya está corriendo.
        work.add_done_callback(release_from_any_thread)
        return await asyncio.wrap_future(work)
