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
import hashlib
import logging
import math
import shutil
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from uuid import UUID

import httpx

from melora.media.artwork_fetch_store import (
    ArtworkFetchStore,
    ClaimedArtwork,
    PublishedOriginal,
    PublishOutcome,
    StorageUsage,
)
from melora.media.artwork_files import (
    InvalidArtworkPathError,
    artwork_root,
    original_path,
    publish_temp_file,
    sweep_orphan_temp_files,
    write_temp_file,
)
from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_store import ArtworkStore
from melora.media.image_cpu import ImageCpu
from melora.media.image_decode import DecodedArtwork, ImageDecodeError, decode_artwork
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
# La especificación no fija tope; diez lotes de margen.
WRITER_MAX_PENDING: Final = 500
RECENT_FAILURE_SECONDS: Final = 600.0
MAX_REMEMBERED_FAILURES: Final = 4096

_THUMBNAIL_SUFFIX: Final = {
    ArtworkKind.COVER: "=w32-h32-l90-rj",
    ArtworkKind.ARTIST: "=w32-h32-p-l90-rj",
}
# Perfil de ingesta (D-247.1, D-247.4): 1280 y sin ampliar. El proveedor devuelve lo
# que tiene si la original es menor; nunca se pide `-s` ni se reescala al guardar.
_INGEST_SUFFIX: Final = {
    ArtworkKind.COVER: "=w1280-h1280-l90-rj",
    ArtworkKind.ARTIST: "=w1280-h1280-p-l90-rj",
}
_THROTTLE_STATUSES: Final = frozenset({403, 429})
_SERVER_ERROR_FROM: Final = 500
_NOT_FOUND_STATUS: Final = 404


def thumbnail_url(source_url_canonical: str, kind: ArtworkKind) -> str:
    """La URL canónica (`<tipo>:<url sin sufijo>`) con el sufijo de la miniatura."""
    _, _, base_url = source_url_canonical.partition(":")
    return base_url + _THUMBNAIL_SUFFIX[kind]


def ingest_url(source_url_canonical: str, kind: ArtworkKind) -> str:
    """La misma URL canónica con el sufijo del perfil de ingesta (1280)."""
    _, _, base_url = source_url_canonical.partition(":")
    return base_url + _INGEST_SUFFIX[kind]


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
        on_flushed: Callable[[], None] | None = None,
        max_pending: int = WRITER_MAX_PENDING,
    ) -> None:
        self._store = store
        self._max_pending = max_pending
        self._flush_seconds = flush_seconds
        self._batch_size = batch_size
        # Despierta al paso 2 en cuanto termina un lote del paso 1 (§1.5).
        self._on_flushed = on_flushed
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
        # Con la base caída los envíos superan a los lotes: se suelta lo más antiguo
        # (el paso 2 lo recalcula) en vez de crecer sin límite.
        while len(self._pending) > self._max_pending:
            del self._pending[next(iter(self._pending))]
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
        if self._on_flushed is not None:
            try:
                self._on_flushed()
            except Exception as exc:
                logger.error("Falló el aviso de lote de BlurHash (%s)", type(exc).__name__)

    async def _run(self) -> None:
        # Un fallo no mata el bucle: sin él `_pending` crecería y ningún BlurHash
        # de miniatura se escribiría hasta reiniciar (R-M2). El lote fallido se
        # descarta; el paso 2 vuelve a calcularlo.
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._is_full.wait(), self._flush_seconds)
            try:
                await self.flush()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("Falló un lote de BlurHash de miniatura (%s)", type(exc).__name__)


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

    def start(self) -> None:
        """Arranca el escritor de BlurHash; los trabajadores nacen con la primera petición."""
        self._writer.start()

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
        # Los trabajadores vivos pueden estar todos bloqueados en una descarga lenta: se
        # cuentan contra el tope de concurrencia, no contra la cola, o una sesión con dos
        # miniaturas atascadas dejaría esperando a las de las demás.
        for _ in range(min(self._concurrency - len(self._workers), len(self._queue))):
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


# --- Paso 2: la portada buena (S5a) ---------------------------------------------------

LEASE_SECONDS: Final = 60
#: Espera máxima del *fetch-through* de la ruta de bytes (ADR-0007 §10).
FETCH_THROUGH_WAIT_SECONDS: Final = 3.0
IDLE_WAKE_SECONDS: Final = 10.0
BUDGET_REFUSAL_DELAY_SECONDS: Final = 30 * 60
BRAKED_HOST_MIN_DELAY_SECONDS: Final = 30
DEFAULT_FETCH_WORKERS: Final = 2
MAX_FETCH_ATTEMPTS: Final = 6
CONSECUTIVE_NOT_FOUND_LIMIT: Final = 2
MAX_REMEMBERED_NOT_FOUND: Final = 4096
#: El original más sus derivados WebP, estimados como máximo igual de grandes (§1.5, M3).
STORAGE_FACTOR: Final = 2
PERSISTENT_WARNING_RATIO: Final = 0.8
# Espera tras el intento 1, 2, 3, 4 y 5; el sexto fallo es definitivo.
RETRY_DELAYS_SECONDS: Final = (60, 5 * 60, 30 * 60, 2 * 3600, 12 * 3600)

_MIME_TYPE_BY_FORMAT: Final = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


@dataclass(frozen=True, slots=True)
class ArtworkStorageLimits:
    """`artwork_storage_budget` y `artwork_min_free_bytes` de la spec §1.5 (M3)."""

    storage_budget_bytes: int
    min_free_bytes: int


@dataclass(frozen=True, slots=True)
class _Downloaded:
    source_url_canonical: str
    content: bytes
    content_type: str


@dataclass(frozen=True, slots=True)
class _FetchFailure:
    """Por qué no se bajó ninguna fuente. Exactamente uno de los motivos."""

    has_no_sources: bool = False
    is_not_found: bool = False
    braked_for_seconds: float | None = None


def _free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def _sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class ArtworkFetcher:
    """Bucle `artwork-fetcher` del *lifespan*: reclama, descarga, publica y reintenta.

    La API es un único proceso. Varias réplicas no se pisarían: la reclamación usa
    `FOR UPDATE SKIP LOCKED` y un lease, y el *fetch-through* de §1.7 usa la misma
    condición `reclamable`, así que una fila se descarga una sola vez.
    """

    def __init__(
        self,
        *,
        store: ArtworkFetchStore,
        fetcher: ImageFetcher,
        limiter: ImageHostLimiter,
        image_cpu: ImageCpu,
        media_root: Path,
        limits: ArtworkStorageLimits,
        workers: int = DEFAULT_FETCH_WORKERS,
        idle_seconds: float = IDLE_WAKE_SECONDS,
        free_bytes: Callable[[Path], int] = _free_bytes,
        dev_fetch_delay_seconds: float = 0.0,
        make_room: Callable[[], Awaitable[int]] | None = None,
    ) -> None:
        # Desalojo LRU de un lote (S12): se intenta una vez antes de negarse por presupuesto.
        self._make_room = make_room
        # Sólo para el paquete de prueba del owner (§10 E3): la configuración ya lo
        # deja a 0 fuera de desarrollo.
        self._dev_fetch_delay_seconds = dev_fetch_delay_seconds
        self._store = store
        self._fetcher = fetcher
        self._limiter = limiter
        self._image_cpu = image_cpu
        self._root = artwork_root(media_root)
        self._limits = limits
        self._worker_count = workers
        self._idle_seconds = idle_seconds
        self._free_bytes = free_bytes
        self._wake_event = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        # Dos 404 seguidos en todas las fuentes cierran la fila (§1.5). No hay columna
        # para contarlos: es memoria de la instancia, y el tope de 6 intentos es la
        # red de seguridad si se pierde al reiniciar.
        self._not_found_streak: dict[UUID, int] = {}
        self._through_tasks: dict[UUID, asyncio.Task[None]] = {}

    def start(self) -> None:
        """Barre los temporales huérfanos y arranca los trabajadores."""
        if self._tasks:
            return
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            removed = sweep_orphan_temp_files(self._root)
        except OSError:
            logger.exception("No se pudieron preparar los ficheros de carátulas")
        else:
            if removed:
                logger.info("Barridos %d temporales huérfanos de carátulas", removed)
        loop = asyncio.get_running_loop()
        self._tasks = [
            loop.create_task(self._work(), name=f"artwork-fetcher-{index}")
            for index in range(self._worker_count)
        ]

    def wake(self) -> None:
        self._wake_event.set()

    async def aclose(self) -> None:
        tasks, self._tasks = self._tasks, []
        tasks.extend(self._through_tasks.values())
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def process_next(self) -> bool:
        """Reclama y procesa una fila. `False` si no había ninguna que reclamar."""
        claim = await self._store.claim_next(LEASE_SECONDS)
        if claim is None:
            return False
        await self._process(claim)
        return True

    async def fetch_through(
        self, artwork_id: UUID, wait_seconds: float = FETCH_THROUGH_WAIT_SECONDS
    ) -> None:
        """Adelanta la descarga de una fila `pending`/`failed` y espera `wait_seconds` como mucho.

        Reutiliza el paso 2 para **esa** fila: sólo si es reclamable (calendario de
        reintentos y lease respetados, R-M3) y hay hueco de portadas para su host. Si no
        llega a tiempo la descarga sigue en segundo plano (no se cancela con `wait_for`).
        Quien llama relee la fila después.
        """
        task = self._through_tasks.get(artwork_id)
        if task is None:
            task = asyncio.get_running_loop().create_task(self._fetch_through(artwork_id))
            self._through_tasks[artwork_id] = task
            task.add_done_callback(lambda _: self._through_tasks.pop(artwork_id, None))
        await asyncio.wait({task}, timeout=wait_seconds)

    async def _fetch_through(self, artwork_id: UUID) -> None:
        try:
            claim = await self._store.claim_one(artwork_id, LEASE_SECONDS)
            if claim is None:
                return
            if claim.source_urls and not self._has_cover_slot(claim):
                # Sin hueco: se suelta el lease sin consumir intento y el calendario sigue.
                await self._store.defer(artwork_id, 0)
                return
            await self._process(claim)
        except DatabaseUnavailableError:
            logger.warning("El fetch-through de una carátula no pudo hablar con la base de datos")
        except Exception:
            logger.exception("Fallo inesperado en el fetch-through de una carátula")

    def _has_cover_slot(self, claim: ClaimedArtwork) -> bool:
        host = httpx.URL(ingest_url(claim.source_urls[0], claim.kind)).host
        return self._limiter.has_slot_now(ImageSlotClass.COVER, host)

    async def _work(self) -> None:
        # Un fallo no mata el bucle: sin él ninguna carátula se bajaría y nada lo diría.
        # Si una fila se queda a medias, su lease caduca solo a los 60 s.
        while True:
            try:
                if await self.process_next():
                    continue
            except asyncio.CancelledError:
                raise
            except DatabaseUnavailableError:
                logger.warning("El paso 2 de carátulas no pudo hablar con la base de datos")
            except Exception:
                logger.exception("Fallo inesperado en el paso 2 de carátulas")
            await self._wait_for_wake()

    async def _wait_for_wake(self) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake_event.wait(), self._idle_seconds)
        self._wake_event.clear()

    async def _process(self, claim: ClaimedArtwork) -> None:
        if self._dev_fetch_delay_seconds > 0:
            await asyncio.sleep(self._dev_fetch_delay_seconds)
        downloaded = await self._download(claim)
        if isinstance(downloaded, _FetchFailure):
            await self._handle_fetch_failure(claim, downloaded)
            return
        self._not_found_streak.pop(claim.artwork_id, None)
        try:
            decoded = await decode_artwork(
                self._image_cpu, downloaded.content, downloaded.content_type, "cover"
            )
            content_hash = await self._image_cpu.run(_sha256_hex, downloaded.content)
        except ImageDecodeError as error:
            logger.warning("Portada rechazada por el decodificador: %s", error.reason)
            await self._record_failed_attempt(claim)
            return
        await self._publish(claim, downloaded, decoded, content_hash)

    async def _download(self, claim: ClaimedArtwork) -> _Downloaded | _FetchFailure:
        if not claim.source_urls:
            return _FetchFailure(has_no_sources=True)
        is_not_found = True
        for source_url_canonical in claim.source_urls:
            url = ingest_url(source_url_canonical, claim.kind)
            host = httpx.URL(url).host
            try:
                async with await self._limiter.acquire(ImageSlotClass.COVER, host):
                    fetched = await self._fetcher.fetch(url, kind="cover")
            except ImageHostBrakedError as braked:
                return _FetchFailure(braked_for_seconds=braked.retry_after_seconds)
            except ImageFetchError as error:
                if _is_throttle(error):
                    self._limiter.report_throttled(host)
                if error.status_code != _NOT_FOUND_STATUS:
                    is_not_found = False
                continue
            self._limiter.report_success(host)
            return _Downloaded(source_url_canonical, fetched.content, fetched.content_type)
        return _FetchFailure(is_not_found=is_not_found)

    async def _handle_fetch_failure(self, claim: ClaimedArtwork, failure: _FetchFailure) -> None:
        if failure.braked_for_seconds is not None:
            delay = max(BRAKED_HOST_MIN_DELAY_SECONDS, math.ceil(failure.braked_for_seconds))
            await self._store.defer(claim.artwork_id, delay)
            return
        if failure.has_no_sources:
            await self._give_up(claim)
            return
        if failure.is_not_found:
            streak = self._not_found_streak.get(claim.artwork_id, 0) + 1
            if streak >= CONSECUTIVE_NOT_FOUND_LIMIT:
                await self._give_up(claim)
                return
            self._remember_not_found(claim.artwork_id, streak)
        else:
            self._not_found_streak.pop(claim.artwork_id, None)
        await self._record_failed_attempt(claim)

    def _remember_not_found(self, artwork_id: UUID, streak: int) -> None:
        self._not_found_streak.pop(artwork_id, None)
        self._not_found_streak[artwork_id] = streak
        if len(self._not_found_streak) > MAX_REMEMBERED_NOT_FOUND:
            del self._not_found_streak[next(iter(self._not_found_streak))]

    async def _record_failed_attempt(self, claim: ClaimedArtwork) -> None:
        attempts = claim.fetch_attempts + 1
        if attempts >= MAX_FETCH_ATTEMPTS:
            await self._give_up(claim)
            return
        await self._store.record_failure(
            claim.artwork_id, attempts, RETRY_DELAYS_SECONDS[attempts - 1]
        )

    async def _give_up(self, claim: ClaimedArtwork) -> None:
        self._not_found_streak.pop(claim.artwork_id, None)
        await self._store.mark_permanently_unavailable(claim.artwork_id, claim.fetch_attempts + 1)

    async def _publish(
        self,
        claim: ClaimedArtwork,
        downloaded: _Downloaded,
        decoded: DecodedArtwork,
        content_hash: str,
    ) -> None:
        try:
            destination = original_path(self._root, content_hash, decoded.extension)
        except InvalidArtworkPathError:
            logger.error("El hash o la extensión de una portada no son válidos")
            await self._record_failed_attempt(claim)
            return
        size = len(downloaded.content)
        if await self._refuses_for_budget(size):
            await self._store.defer(claim.artwork_id, BUDGET_REFUSAL_DELAY_SECONDS)
            return
        survivor_id = await self._store.find_hash_owner(claim.artwork_id, content_hash)
        if survivor_id is not None:
            await self._on_duplicate_hash(claim, survivor_id)
            return
        temp_path = await asyncio.to_thread(write_temp_file, self._root, downloaded.content)
        try:
            await asyncio.to_thread(publish_temp_file, temp_path, destination)
        finally:
            await asyncio.to_thread(temp_path.unlink, True)
        original = PublishedOriginal(
            content_hash=content_hash,
            mime_type=_MIME_TYPE_BY_FORMAT[decoded.image_format],
            width=decoded.width,
            height=decoded.height,
            byte_size=size,
            blurhash=decoded.blurhash,
        )
        outcome = await self._store.publish(
            claim.artwork_id, downloaded.source_url_canonical, original
        )
        if outcome is PublishOutcome.DUPLICATE_HASH:
            survivor_id = await self._store.find_hash_owner(claim.artwork_id, content_hash)
            await self._on_duplicate_hash(claim, survivor_id)

    async def _refuses_for_budget(self, new_bytes: int) -> bool:
        """M3: se comprueba **antes** de publicar. Un aviso en el registro, nunca silencioso.

        Si no cabe, se pide un desalojo LRU de un lote (S12) y se mide **una** vez más.
        """
        if not await self._exceeds_limits(new_bytes):
            return False
        if self._make_room is None or await self._make_room() == 0:
            return True
        return await self._exceeds_limits(new_bytes)

    async def _exceeds_limits(self, new_bytes: int) -> bool:
        usage = await self._store.storage_usage()
        budget = self._limits.storage_budget_bytes
        self._warn_if_persistent_near_budget(usage)
        if (usage.total_bytes + new_bytes) * STORAGE_FACTOR > budget:
            logger.warning("Presupuesto de carátulas agotado: no se publica la portada")
            return True
        free = await asyncio.to_thread(self._free_bytes, self._root)
        if free - new_bytes < self._limits.min_free_bytes:
            logger.warning("Poco espacio libre en el volumen: no se publica la portada")
            return True
        return False

    def _warn_if_persistent_near_budget(self, usage: StorageUsage) -> None:
        if usage.persistent_bytes * STORAGE_FACTOR > PERSISTENT_WARNING_RATIO * (
            self._limits.storage_budget_bytes
        ):
            logger.warning(
                "Las carátulas persistentes pasan del 80 %% del presupuesto: "
                "el desalojo no puede liberarlas"
            )

    async def _on_duplicate_hash(self, claim: ClaimedArtwork, survivor_id: UUID | None) -> None:
        """Colapso por hash (spec §1.5): otra fila ya tiene este contenido.

        La fila reclamada pasa a alias de la superviviente. Si no se puede (la
        superviviente desapareció entre medias o es ella misma un alias), se pospone
        sin consumir un intento y queda un aviso en el registro.
        """
        if survivor_id is not None and await self._store.collapse_into(
            claim.artwork_id, survivor_id
        ):
            self._not_found_streak.pop(claim.artwork_id, None)
            return
        logger.warning("Portada con el hash de otra fila (%s): no se pudo fusionar", survivor_id)
        await self._store.defer(claim.artwork_id, BUDGET_REFUSAL_DELAY_SECONDS)
