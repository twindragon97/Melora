"""Paso 1 de la ingesta: de la miniatura al BlurHash (m27-artwork §1.5, S4b2).

La miniatura no toca la base de datos al terminar (R-M1): se descarga, se
decodifica en `image_cpu` y el BlurHash **se devuelve en memoria**. Un escritor
único lo guarda después, en un `UPDATE` por lote, y avisa con
`notify_artwork_changed`. Ninguna miniatura pide una conexión del pool.

Trabajo acotado (M5): una cola global de pendientes que, al llenarse, **descarta
la más antigua** (no se pierde nada: el paso 2 calcula el BlurHash desde la
portada), un tope de miniaturas por sesión y *single-flight* por `artwork_id`.
La API es un único proceso, así que todo esto vive en memoria.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final
from uuid import UUID

import httpx

from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_store import ArtworkStore
from melora.media.image_cpu import ImageCpu
from melora.media.image_decode import ImageDecodeError, decode_artwork
from melora.media.image_fetch import ImageFetcher, ImageFetchError
from melora.media.image_host_limiter import (
    THUMBNAIL_SLOTS,
    ImageHostBrakedError,
    ImageHostLimiter,
    ImageSlotClass,
)
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

MAX_PENDING_THUMBNAILS: Final = 2000
MAX_THUMBNAILS_PER_SESSION: Final = 48
WRITER_FLUSH_SECONDS: Final = 0.25
WRITER_BATCH_SIZE: Final = 50
RECENT_FAILURE_SECONDS: Final = 600.0
MAX_REMEMBERED_FAILURES: Final = 4096

_THUMBNAIL_SUFFIX: Final = {
    ArtworkKind.COVER: "=w32-h32-l90-rj",
    ArtworkKind.ARTIST: "=w32-h32-p-l90-rj",
}
_THROTTLE_STATUSES: Final = frozenset({403, 429})
_SERVER_ERROR_FROM: Final = 500


def thumbnail_url(source_url_canonical: str, kind: ArtworkKind) -> str:
    """La URL canónica (`<tipo>:<url sin sufijo>`) con el sufijo de la miniatura."""
    _, _, base_url = source_url_canonical.partition(":")
    return base_url + _THUMBNAIL_SUFFIX[kind]


def _is_throttle(error: ImageFetchError) -> bool:
    status = error.status_code
    return status is not None and (status in _THROTTLE_STATUSES or status >= _SERVER_ERROR_FROM)


class BlurhashBatchWriter:
    """Guarda los BlurHash por lotes: cada 250 ms o al llenarse 50."""

    def __init__(
        self,
        store: ArtworkStore,
        *,
        flush_seconds: float = WRITER_FLUSH_SECONDS,
        batch_size: int = WRITER_BATCH_SIZE,
    ) -> None:
        self._store = store
        self._flush_seconds = flush_seconds
        self._batch_size = batch_size
        self._pending: dict[UUID, str] = {}
        self._is_full = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self.flush()

    def submit(self, artwork_id: UUID, blurhash: str) -> None:
        self._pending[artwork_id] = blurhash
        if len(self._pending) >= self._batch_size:
            self._is_full.set()

    async def flush(self) -> None:
        """Un `UPDATE` con todo lo pendiente. Un fallo se registra y el lote se descarta:
        el paso 2 vuelve a calcular el BlurHash de esas filas."""
        batch, self._pending = self._pending, {}
        self._is_full.clear()
        if not batch:
            return
        try:
            await self._store.write_blurhashes(batch)
        except DatabaseUnavailableError:
            logger.warning("No se guardó un lote de %d BlurHash de miniatura", len(batch))

    async def _run(self) -> None:
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._is_full.wait(), self._flush_seconds)
            await self.flush()


@dataclass(slots=True)
class _ThumbnailJob:
    artwork_id: UUID
    source_url_canonical: str
    kind: ArtworkKind
    session_id: str
    future: asyncio.Future[str | None]


class ArtworkThumbnailIngest:
    def __init__(
        self,
        *,
        fetcher: ImageFetcher,
        limiter: ImageHostLimiter,
        image_cpu: ImageCpu,
        writer: BlurhashBatchWriter,
        max_pending: int = MAX_PENDING_THUMBNAILS,
        max_per_session: int = MAX_THUMBNAILS_PER_SESSION,
        concurrency: int = THUMBNAIL_SLOTS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetcher = fetcher
        self._limiter = limiter
        self._image_cpu = image_cpu
        self._writer = writer
        self._max_pending = max_pending
        self._max_per_session = max_per_session
        self._concurrency = concurrency
        self._clock = clock
        self._queue: deque[_ThumbnailJob] = deque()
        self._jobs_by_artwork: dict[UUID, _ThumbnailJob] = {}
        self._jobs_by_session: dict[str, int] = {}
        self._failed_at: dict[UUID, float] = {}
        self._workers: set[asyncio.Task[None]] = set()

    def request_thumbnail(
        self,
        *,
        session_id: str,
        artwork_id: UUID,
        source_url_canonical: str,
        kind: ArtworkKind,
    ) -> asyncio.Future[str | None]:
        """El BlurHash en memoria, o `None` si no se pudo o no se encoló.

        El futuro no se cancela si quien espera se cansa (§1.9): el trabajo sigue
        en segundo plano y el escritor guarda el resultado. Envolverlo con
        `asyncio.wait(..., timeout=...)` y no con `wait_for`.
        """
        existing = self._jobs_by_artwork.get(artwork_id)
        if existing is not None:
            return existing.future
        future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
        if self._failed_recently(artwork_id) or (
            self._jobs_by_session.get(session_id, 0) >= self._max_per_session
        ):
            future.set_result(None)
            return future
        job = _ThumbnailJob(artwork_id, source_url_canonical, kind, session_id, future)
        if len(self._queue) >= self._max_pending:
            self._finish(self._queue.popleft(), None)
        self._queue.append(job)
        self._jobs_by_artwork[artwork_id] = job
        self._jobs_by_session[session_id] = self._jobs_by_session.get(session_id, 0) + 1
        self._start_workers()
        return future

    def has_failed_recently(self, artwork_id: UUID) -> bool:
        return self._failed_recently(artwork_id)

    async def aclose(self) -> None:
        for worker in list(self._workers):
            worker.cancel()
        for worker in list(self._workers):
            with contextlib.suppress(asyncio.CancelledError):
                await worker
        while self._queue:
            self._finish(self._queue.popleft(), None)
        await self._writer.aclose()

    def _start_workers(self) -> None:
        while len(self._workers) < min(self._concurrency, len(self._queue)):
            worker = asyncio.get_running_loop().create_task(self._work())
            self._workers.add(worker)
            worker.add_done_callback(self._workers.discard)

    async def _work(self) -> None:
        while self._queue:
            job = self._queue.popleft()
            blurhash: str | None = None
            try:
                blurhash = await self._compute_blurhash(job)
            except asyncio.CancelledError:
                self._finish(job, None)
                raise
            except Exception:
                logger.exception("Fallo inesperado en la miniatura de una carátula")
                self._remember_failure(job.artwork_id)
            if blurhash is not None:
                self._writer.submit(job.artwork_id, blurhash)
            self._finish(job, blurhash)

    async def _compute_blurhash(self, job: _ThumbnailJob) -> str | None:
        """Un fallo deja la fila sin BlurHash y sin tocar sus intentos: el paso 2 lo reintenta."""
        url = thumbnail_url(job.source_url_canonical, job.kind)
        host = httpx.URL(url).host
        try:
            async with await self._limiter.acquire(ImageSlotClass.THUMBNAIL, host):
                fetched = await self._fetcher.fetch(url, kind="thumbnail")
        except ImageHostBrakedError:
            return None
        except ImageFetchError as error:
            if _is_throttle(error):
                self._limiter.report_throttled(host)
            self._remember_failure(job.artwork_id)
            return None
        self._limiter.report_success(host)
        try:
            decoded = await decode_artwork(
                self._image_cpu, fetched.content, fetched.content_type, "thumbnail"
            )
        except ImageDecodeError:
            self._remember_failure(job.artwork_id)
            return None
        return decoded.blurhash

    def _finish(self, job: _ThumbnailJob, blurhash: str | None) -> None:
        self._jobs_by_artwork.pop(job.artwork_id, None)
        remaining = self._jobs_by_session.get(job.session_id, 0) - 1
        if remaining > 0:
            self._jobs_by_session[job.session_id] = remaining
        else:
            self._jobs_by_session.pop(job.session_id, None)
        if not job.future.done():
            job.future.set_result(blurhash)

    def _remember_failure(self, artwork_id: UUID) -> None:
        self._failed_at.pop(artwork_id, None)
        self._failed_at[artwork_id] = self._clock()
        if len(self._failed_at) > MAX_REMEMBERED_FAILURES:
            del self._failed_at[next(iter(self._failed_at))]

    def _failed_recently(self, artwork_id: UUID) -> bool:
        failed_at = self._failed_at.get(artwork_id)
        if failed_at is None:
            return False
        if self._clock() - failed_at < RECENT_FAILURE_SECONDS:
            return True
        del self._failed_at[artwork_id]
        return False
