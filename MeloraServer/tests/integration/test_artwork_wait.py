"""M27 T3a: la espera acotada a las miniaturas ([DA-2], §1.9, S10) contra `melora_ci`.

Se prueba por `ArtworkServing.load`, que es donde las rutas piden la espera (S9a): el motor
es el de `melora_app` con un *pool* de verdad (2 conexiones, sin desbordamiento), porque lo
que se quiere ver es que esperar no retiene conexiones. El CDN es el falso de T1/T2 (nunca
red), y la ingesta y su escritor se arrancan a mano como lo hace `app.py`, porque con
`ASGITransport` el `lifespan` no corre.

Tolerancia de las medidas (ε = 0,35 s sobre los 0,4 s del presupuesto): lo medido incluye lo
que hay **antes** de esperar (el alta de las fuentes, la resolución y la lectura de fuentes,
unas pocas consultas cortas, con cinco peticiones compitiendo por 2 conexiones) y la
planificación del bucle. Un CDN de 2 s deja la diferencia con una espera sin tope en
más de un segundo y medio, así que el ε no puede enmascarar el fallo que se busca.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from melora.interfaces.http.artwork_serving import ArtworkServing, RequestArtwork
from melora.media.artwork_ingest import ArtworkThumbnailIngest, BlurhashBatchWriter
from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_refs import ArtworkRefs
from melora.media.artwork_store import ArtworkStore, SourceRef
from melora.media.artwork_wait import ArtworkWait
from melora.media.image_cpu import ImageCpu
from melora.media.image_host_limiter import THUMBNAIL_SLOTS, ImageHostLimiter, ImageSlotClass
from melora.platform.config import Settings
from tests.integration.test_artwork_ingest import (  # noqa: F401  (fixtures y ayudas de T1)
    FakeImageServer,
    _artwork_row,
    _image_fetcher,
    _jpeg,
    _public_url,
    _seed,
    _source_url,
    app_engine,
    owner_engine,
    server,
)
from tests.integration.test_artwork_route import SlowImageServer  # noqa: F401  (T2)
from tests.integration.test_media_audio_endpoint import _KEYRING

TIMEOUT_SECONDS = 30.0
# Literal a propósito: importar la constante de producción movería el tope con la mutación.
BUDGET_SECONDS = 0.4
EPSILON_SECONDS = 0.35
SLOW_HOST_SECONDS = 2.0
_HOST_FAST_CEILING_SECONDS = 0.3


async def _bounded[T](awaitable) -> T:
    async with asyncio.timeout(TIMEOUT_SECONDS):
        return await awaitable


class _CountingSlowServer(SlowImageServer):
    """Como el lento de T2, pero cuenta las peticiones **al llegar**, no al contestar."""

    def __init__(self, delay_seconds: float) -> None:
        super().__init__(delay_seconds)
        self.started = 0

    async def _slow(self, request: httpx.Request) -> httpx.Response:
        self.started += 1
        return await super()._slow(request)


class _Stack:
    """Lo que `app.py` cablea alrededor de la espera, sobre un motor con *pool* real."""

    def __init__(self, engine: AsyncEngine, image_server: FakeImageServer) -> None:
        store = ArtworkStore(engine)
        self.limiter = ImageHostLimiter()
        self.ingest = ArtworkThumbnailIngest(
            fetcher=_image_fetcher(image_server),
            limiter=self.limiter,
            image_cpu=ImageCpu(),
            writer=BlurhashBatchWriter(store, flush_seconds=0.1),
        )
        self.ingest.start()
        self.store = store
        # Sin `budget_seconds`: el presupuesto es el de producción (la mutación lo quita ahí).
        self.serving = ArtworkServing(
            ArtworkRefs(engine),
            lambda: _KEYRING,
            store=store,
            wait=ArtworkWait(sources=store, ingest=self.ingest, limiter=self.limiter),
        )

    async def timed_load(
        self, names: list[str], *, wait_for_thumbnails: bool = True
    ) -> tuple[float, RequestArtwork]:
        session = SimpleNamespace(user_id=uuid.uuid4(), session_id=uuid.uuid4())
        sources = [SourceRef(_public_url(name), ArtworkKind.COVER) for name in names]
        started = time.perf_counter()
        artwork = await _bounded(
            self.serving.load(
                session,  # type: ignore[arg-type]
                external_sources=sources,
                wait_for_thumbnails=wait_for_thumbnails,
            )
        )
        return time.perf_counter() - started, artwork


@pytest.fixture
async def pool_engine(
    owner_engine: AsyncEngine,  # noqa: F811
    test_db_env: Settings,
) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        test_db_env.app_database_url, pool_size=2, max_overflow=0, pool_timeout=5
    )
    yield engine
    await engine.dispose()


def _names(prefix: str, count: int) -> list[str]:
    return [f"{prefix}-{index}-{uuid.uuid4().hex[:8]}" for index in range(count)]


def _serve_all(image_server: FakeImageServer, names: list[str]) -> None:
    for index, name in enumerate(names):
        image_server.serve(name, _jpeg((40 + index * 20 % 200, 90, 200 - index * 10 % 150), 32))


def _artwork_ids(artwork: RequestArtwork, names: list[str]) -> list[uuid.UUID]:
    return [artwork.external[_source_url(name)].artwork_id for name in names]


async def _wait_for_blurhashes(
    owner_engine: AsyncEngine, artwork_ids: list[uuid.UUID]  # noqa: F811
) -> dict[uuid.UUID, str]:
    """Sondea la base (como propietario) hasta que todas tienen BlurHash o vence el tope."""
    async with asyncio.timeout(15):
        while True:
            rows = [await _artwork_row(owner_engine, artwork_id) for artwork_id in artwork_ids]
            if all(row["blurhash"] is not None for row in rows):
                return {row["id"]: row["blurhash"] for row in rows}
            await asyncio.sleep(0.1)


# --- 1. host rápido: llega con BlurHash --------------------------------------------------


@pytest.fixture
async def fast_stack(pool_engine: AsyncEngine, server: FakeImageServer) -> AsyncIterator[_Stack]:  # noqa: F811
    built = _Stack(pool_engine, server)
    yield built
    await _bounded(built.ingest.aclose())


async def test_a_fast_host_answers_with_the_blurhash_of_every_new_cover_inside_the_budget(
    fast_stack: _Stack,
    server: FakeImageServer,  # noqa: F811
    owner_engine: AsyncEngine,  # noqa: F811
) -> None:
    names = _names("rapida", 3)
    _serve_all(server, names)

    elapsed, artwork = await fast_stack.timed_load(names)

    assert elapsed <= BUDGET_SECONDS + EPSILON_SECONDS
    refs = [artwork.external[_source_url(name)] for name in names]
    assert [ref.state for ref in refs] == ["pending"] * 3
    assert all(ref.blurhash for ref in refs)
    assert len({ref.blurhash for ref in refs}) == 3
    # Y esos mismos BlurHash acaban guardados por el escritor por lotes.
    stored = await _wait_for_blurhashes(owner_engine, [ref.artwork_id for ref in refs])
    assert stored == {ref.artwork_id: ref.blurhash for ref in refs}


# --- 2. host lento y cinco peticiones a la vez --------------------------------------------


@pytest.fixture
async def slow_server() -> _CountingSlowServer:
    return _CountingSlowServer(delay_seconds=SLOW_HOST_SECONDS)


@pytest.fixture
async def slow_stack(
    pool_engine: AsyncEngine, slow_server: _CountingSlowServer
) -> AsyncIterator[_Stack]:
    built = _Stack(pool_engine, slow_server)
    yield built
    await _bounded(built.ingest.aclose())


async def test_five_concurrent_requests_on_a_slow_host_each_answer_within_budget_without_exhausting_the_pool(
    slow_stack: _Stack,
    slow_server: _CountingSlowServer,
    pool_engine: AsyncEngine,
    owner_engine: AsyncEngine,  # noqa: F811
) -> None:
    groups = [_names(f"lenta{group}", 2) for group in range(5)]
    for names in groups:
        _serve_all(slow_server, names)

    async def probe_pool_during_the_waits() -> float:
        # Con todas las peticiones ya esperando, una consulta cualquiera del mismo
        # motor (2 conexiones, sin desbordamiento) tiene que salir enseguida.
        await asyncio.sleep(0.3)
        started = time.perf_counter()
        async with pool_engine.connect() as connection:
            await _bounded(connection.execute(text("SELECT 1")))
        return time.perf_counter() - started

    started = time.perf_counter()
    *results, probe_seconds = await _bounded(
        asyncio.gather(
            *(slow_stack.timed_load(names) for names in groups), probe_pool_during_the_waits()
        )
    )
    total = time.perf_counter() - started

    elapsed = [seconds for seconds, _ in results]
    assert max(elapsed) <= BUDGET_SECONDS + EPSILON_SECONDS, elapsed
    assert total < SLOW_HOST_SECONDS, total
    assert probe_seconds < 0.2, probe_seconds
    assert pool_engine.pool.checkedout() == 0  # type: ignore[attr-defined]
    # Nadie tenía BlurHash a tiempo: el CDN tarda más que el presupuesto.
    for _, artwork in results:
        assert all(ref.blurhash is None for ref in artwork.external.values())

    # No se cancelaron: sin más peticiones, el BlurHash acaba en la base.
    artwork_ids = [
        artwork_id
        for (_, artwork), names in zip(results, groups, strict=True)
        for artwork_id in _artwork_ids(artwork, names)
    ]
    stored = await _wait_for_blurhashes(owner_engine, artwork_ids)
    assert len(stored) == 10
    assert slow_server.started == 10


# --- 3. cupo saturado: no espera ----------------------------------------------------------


async def test_with_the_thumbnail_slots_saturated_the_response_does_not_wait_and_the_work_stays_queued(
    slow_stack: _Stack,
    slow_server: _CountingSlowServer,
    owner_engine: AsyncEngine,  # noqa: F811
) -> None:
    names = _names("saturada", 3)
    _serve_all(slow_server, names)
    # `acquire` y no `try_acquire`: el ritmo (20/s) rechazaría los tomados de golpe.
    held = [
        await _bounded(
            slow_stack.limiter.acquire(ImageSlotClass.THUMBNAIL, "lh3.googleusercontent.com")
        )
        for _ in range(THUMBNAIL_SLOTS)
    ]
    await asyncio.sleep(0.1)  # que pase el turno de ritmo: lo único que falta es hueco
    assert not slow_stack.limiter.has_slot_now(ImageSlotClass.THUMBNAIL, "lh3.googleusercontent.com")
    try:
        # Se mide con el CDN lento: si esperara, tardaría el presupuesto entero.
        elapsed, artwork = await slow_stack.timed_load(names)
        assert elapsed < _HOST_FAST_CEILING_SECONDS, elapsed
        assert all(ref.blurhash is None for ref in artwork.external.values())
        await asyncio.sleep(0.3)
        assert slow_server.started == 0  # nadie bajó nada: no había hueco
    finally:
        for slot in held:
            slot.release()

    # Quedó encolado, no perdido: al liberarse los cupos se baja y se guarda.
    await _wait_for_blurhashes(owner_engine, _artwork_ids(artwork, names))
    assert slow_server.started == 3


# --- 4. Descargas no espera ---------------------------------------------------------------


async def test_a_load_for_downloads_does_not_wait_nor_request_any_thumbnail(
    slow_stack: _Stack, slow_server: _CountingSlowServer, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    names = _names("descargas", 2)
    _serve_all(slow_server, names)

    elapsed, artwork = await slow_stack.timed_load(names, wait_for_thumbnails=False)

    assert elapsed < _HOST_FAST_CEILING_SECONDS, elapsed
    assert [artwork.external[_source_url(name)].state for name in names] == ["pending"] * 2
    assert all(ref.blurhash is None for ref in artwork.external.values())
    await asyncio.sleep(0.3)
    assert slow_server.started == 0
    for artwork_id in _artwork_ids(artwork, names):
        assert (await _artwork_row(owner_engine, artwork_id))["blurhash"] is None


# --- 5. `thumbnail_sources` contra filas reales -------------------------------------------


async def test_thumbnail_sources_returns_the_active_source_and_kind_of_each_row(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    store = ArtworkStore(app_engine)
    cover_id = await _seed(owner_engine, f"portada-{uuid.uuid4().hex[:8]}")
    gone_id = await _seed(owner_engine, f"retirada-{uuid.uuid4().hex[:8]}")
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE artwork_source SET state = 'gone' WHERE artwork_id = :id"),
            {"id": gone_id},
        )
    artist_url = f"https://lh3.googleusercontent.com/artista-{uuid.uuid4().hex[:8]}"
    by_canonical = await store.upsert_sources([SourceRef(artist_url, ArtworkKind.ARTIST)])
    (artist_canonical, artist_id), = by_canonical.items()

    found = await _bounded(
        store.thumbnail_sources([cover_id, gone_id, artist_id, uuid.uuid4()])
    )

    assert set(found) == {cover_id, artist_id}  # sin fuente activa o sin fila: no aparece
    cover_row = await _artwork_row(owner_engine, cover_id)
    assert found[cover_id].kind is ArtworkKind.COVER
    assert found[cover_id].source_url_canonical.startswith("cover:https://")
    assert cover_row["kind"] == "cover"
    assert found[artist_id].kind is ArtworkKind.ARTIST
    assert found[artist_id].source_url_canonical == artist_canonical
    assert await store.thumbnail_sources([]) == {}


async def test_thumbnail_sources_gives_one_active_source_when_a_row_has_several(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    store = ArtworkStore(app_engine)
    artwork_id = await _seed(owner_engine, f"doble-{uuid.uuid4().hex[:8]}")
    extra = _source_url(f"otra-{uuid.uuid4().hex[:8]}")
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO artwork_source (id, artwork_id, provider, source_url_canonical, "
                "url_normalizer_version, ingest_profile_version) "
                "VALUES (gen_random_uuid(), :id, 'ytmusic', :url, 1, 1)"
            ),
            {"id": artwork_id, "url": extra},
        )
        urls = {
            row[0]
            for row in await connection.execute(
                text("SELECT source_url_canonical FROM artwork_source WHERE artwork_id = :id"),
                {"id": artwork_id},
            )
        }

    found = await _bounded(store.thumbnail_sources([artwork_id]))

    assert list(found) == [artwork_id]
    assert found[artwork_id].source_url_canonical in urls
