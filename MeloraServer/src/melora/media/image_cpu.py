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


class ImageCpu:
    def __init__(self, threads: int = IMAGE_CPU_THREADS) -> None:
        if threads < 1:
            raise ValueError("image_cpu necesita al menos un hilo")
        self._slots = asyncio.Semaphore(threads)

    async def run[**P, R](self, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        async with self._slots:
            return await asyncio.to_thread(function, *args, **kwargs)
