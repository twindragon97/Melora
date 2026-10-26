"""Derivados WebP perezosos de las carátulas (m27-artwork §1.7, S7b).

Se generan en la primera petición desde el `original` y se guardan en
`<h[0:2]>/<h>/<perfil>.webp`; son desechables. **Nunca se sirve el original**: esta clase
sólo devuelve bytes de derivados.

- Todo el trabajo de Pillow va por `image_cpu` (M4), esperando hueco como mucho 2 s (M6).
- *Single-flight* por `(hash, perfil)`: las peticiones simultáneas comparten una generación
  y una que se cansa no la cancela.
- Escritura a un temporal del mismo sistema de ficheros con `O_EXCL` y `rename` (L5).
- Con el volumen por debajo del mínimo libre, o sin caber en el presupuesto tras un desalojo
  LRU, se sirve **sin guardar** (M3). Nunca se niega servir.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Final

from melora.media.artwork_files import (
    ORIGINAL_EXTENSIONS,
    artwork_root,
    derivative_path,
    original_path,
    publish_temp_file,
    write_temp_file,
)
from melora.media.artwork_fetch_store import StorageUsage
from melora.media.artwork_ingest import STORAGE_FACTOR, ArtworkStorageLimits
from melora.media.artwork_profiles import ARTWORK_PROFILES
from melora.media.image_cpu import ImageCpu
from melora.media.image_decode import ImageDecodeError, render_derivative_sync
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

SLOT_WAIT_SECONDS: Final = 2.0

_MAX_PX_BY_PROFILE: Final = dict(ARTWORK_PROFILES)


class DerivativeUnavailableError(Exception):
    """No hay original legible del que sacar el derivado (desalojado, borrado o corrupto)."""


class OriginalMissingError(DerivativeUnavailableError):
    """El original no está en disco aunque quien llama lo daba por publicado (M27 R-M1).

    Se distingue del original ilegible porque la fila puede recuperarse volviendo a `pending`."""


def _free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def _read_if_present(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _render_from_disk(root: Path, content_hash: str, max_px: int) -> tuple[bytes, int]:
    """El derivado y el tamaño del original que lo originó. Corre en `image_cpu`."""
    for extension in ORIGINAL_EXTENSIONS:
        source = original_path(root, content_hash, extension)
        if source.is_file():
            return render_derivative_sync(source, max_px), source.stat().st_size
    raise OriginalMissingError("el original no está en disco")


class ArtworkDerivatives:
    def __init__(
        self,
        *,
        media_root: Path,
        image_cpu: ImageCpu,
        limits: ArtworkStorageLimits,
        storage_usage: Callable[[], Awaitable[StorageUsage]],
        make_room: Callable[[], Awaitable[int]],
        slot_wait_seconds: float = SLOT_WAIT_SECONDS,
        free_bytes: Callable[[Path], int] = _free_bytes,
    ) -> None:
        self._storage_usage = storage_usage
        self._make_room = make_room
        self._root = artwork_root(media_root)
        self._image_cpu = image_cpu
        self._limits = limits
        self._slot_wait_seconds = slot_wait_seconds
        self._free_bytes = free_bytes
        self._in_flight: dict[tuple[str, str], asyncio.Task[bytes]] = {}

    async def render(self, content_hash: str, profile: str) -> bytes:
        """Bytes WebP del derivado. `ImageCpuBusyError` si no hubo hueco en 2 s;
        `DerivativeUnavailableError` si no se puede generar."""
        destination = derivative_path(self._root, content_hash, profile)
        cached = await asyncio.to_thread(_read_if_present, destination)
        if cached is not None:
            return cached
        key = (content_hash, profile)
        task = self._in_flight.get(key)
        if task is None:
            task = asyncio.get_running_loop().create_task(
                self._generate(content_hash, profile, destination)
            )
            self._in_flight[key] = task
            task.add_done_callback(lambda finished: self._forget(key, finished))
        return await asyncio.shield(task)

    async def aclose(self) -> None:
        """Cancela y espera las generaciones en vuelo al apagar (R-L5)."""
        pending = list(self._in_flight.values())
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    def _forget(self, key: tuple[str, str], finished: asyncio.Task[bytes]) -> None:
        self._in_flight.pop(key, None)
        if not finished.cancelled():
            # Si todos los que esperaban se fueron, nadie leería la excepción.
            finished.exception()

    async def _generate(self, content_hash: str, profile: str, destination: Path) -> bytes:
        try:
            content, original_bytes = await self._image_cpu.run_within(
                self._slot_wait_seconds,
                _render_from_disk,
                self._root,
                content_hash,
                _MAX_PX_BY_PROFILE[profile],
            )
        except ImageDecodeError as error:
            logger.warning("El original de una carátula no se pudo decodificar: %s", error.reason)
            raise DerivativeUnavailableError("original ilegible") from error
        logger.info(
            "Derivado %s generado: %d bytes de %d del original", profile, len(content), original_bytes
        )
        await self._store(destination, content)
        return content

    async def _exceeds_budget(self, new_bytes: int) -> bool:
        usage = await self._storage_usage()
        return (usage.total_bytes + new_bytes) * STORAGE_FACTOR > self._limits.storage_budget_bytes

    async def _fits_budget(self, new_bytes: int) -> bool:
        """Mismo criterio que la ingesta (M3): si no cabe, un desalojo LRU y una medición más."""
        try:
            if not await self._exceeds_budget(new_bytes):
                return True
            if await self._make_room() == 0:
                return False
            return not await self._exceeds_budget(new_bytes)
        except DatabaseUnavailableError:
            # Sin poder medir no se guarda, pero la carátula se sigue sirviendo.
            logger.warning("No se pudo medir el presupuesto de carátulas", exc_info=True)
            return False

    async def _store(self, destination: Path, content: bytes) -> None:
        try:
            free = await asyncio.to_thread(self._free_bytes, self._root)
            if free - len(content) < self._limits.min_free_bytes:
                logger.warning("Poco espacio libre en el volumen: el derivado se sirve sin guardar")
                return
            if not await self._fits_budget(len(content)):
                logger.warning("Presupuesto de carátulas agotado: el derivado se sirve sin guardar")
                return
            temp_path = await asyncio.to_thread(write_temp_file, self._root, content)
            try:
                await asyncio.to_thread(publish_temp_file, temp_path, destination)
            finally:
                await asyncio.to_thread(temp_path.unlink, True)
        except OSError:
            # El derivado es desechable: no poder guardarlo no impide servirlo.
            logger.warning("No se pudo guardar un derivado de carátula", exc_info=True)
