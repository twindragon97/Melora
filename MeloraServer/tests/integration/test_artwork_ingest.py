"""M27 T1: la ingesta de carátulas (pasos 1 y 2 y el colapso) contra `melora_ci`.

Lo que las pruebas unitarias no podían probar, porque necesita PostgreSQL de verdad:
el índice único y la FK diferida de 0039, `unnest(CAST(:x AS uuid[]))` con asyncpg,
`FOR UPDATE SKIP LOCKED`, el `NOTIFY` y los `RETURNING` bajo los permisos de
`melora_app` (que no puede borrar).

Sin red: el cliente anti-SSRF real (`ImageFetcher`) recibe por el constructor un
resolutor fijo y un `httpx.MockTransport` que sirve imágenes generadas con Pillow.
Toda espera lleva tope de tiempo.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.media.artwork_fetch_store import _CLAIM_SQL, ArtworkFetchStore
from melora.media.artwork_files import artwork_root
from melora.media.artwork_ingest import (
    RETRY_DELAYS_SECONDS,
    ArtworkFetcher,
    ArtworkStorageLimits,
    ArtworkThumbnailIngest,
    BlurhashBatchWriter,
)
from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_notify import ARTWORK_CHANNEL
from melora.media.artwork_store import ArtworkStore, SourceRef
from melora.media.image_cpu import ImageCpu
from melora.media.image_fetch import ImageFetcher
from melora.media.image_host_limiter import ImageHostLimiter
from melora.platform.config import Settings

TIMEOUT_SECONDS = 20.0
_HOST = "lh3.googleusercontent.com"
_THUMBNAIL_SUFFIX = "=w32-h32-l90-rj"
_INGEST_SUFFIX = "=w1280-h1280-l90-rj"
_LIMITS = ArtworkStorageLimits(storage_budget_bytes=10**9, min_free_bytes=0)


async def _bounded[T](awaitable) -> T:
    async with asyncio.timeout(TIMEOUT_SECONDS):
        return await awaitable


def _source_url(name: str) -> str:
    return f"cover:https://{_HOST}/{name}"


def _public_url(name: str) -> str:
    return f"https://{_HOST}/{name}=w544-h544-l90-rj"


def _jpeg(color: tuple[int, int, int], size: int = 64) -> bytes:
    image = Image.new("RGB", (size, size), color)
    for offset in range(size):
        image.putpixel((offset, offset), (255 - color[0], 255 - color[1], 255 - color[2]))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


class FakeImageServer:
    """El CDN de imágenes: `{ruta sin sufijo: (estado, bytes)}` y las rutas pedidas."""

    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, bytes]] = {}
        self.requested_paths: list[str] = []

    def serve(self, name: str, content: bytes, status: int = 200) -> None:
        self.routes[f"/{name}"] = (status, content)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requested_paths.append(path)
        status, content = self.routes.get(path[: path.rindex("=")], (404, b""))
        return httpx.Response(status, content=content, headers={"content-type": "image/jpeg"})


async def _fixed_resolver(host: str) -> list[str]:
    return ["8.8.8.8"]


def _image_fetcher(server: FakeImageServer) -> ImageFetcher:
    return ImageFetcher(
        resolver=_fixed_resolver, allowed_hosts={_HOST}, transport=server.transport()
    )


def _cover_fetcher(
    app_engine: AsyncEngine, server: FakeImageServer, media_root: Path
) -> ArtworkFetcher:
    # Un limitador nuevo por instancia: un 500 frena el host 30 s y ese freno
    # aplazaría el siguiente intento en lugar de probar el reintento.
    return ArtworkFetcher(
        store=ArtworkFetchStore(app_engine),
        fetcher=_image_fetcher(server),
        limiter=ImageHostLimiter(),
        image_cpu=ImageCpu(),
        media_root=media_root,
        limits=_LIMITS,
        free_bytes=lambda _path: 10**12,
    )


@pytest.fixture
async def owner_engine(test_db_env: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    await apply_migrations()
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM artwork_source"))
        await connection.execute(text("DELETE FROM artwork"))
    yield engine
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM artwork_source"))
        await connection.execute(text("DELETE FROM artwork"))
    await engine.dispose()


@pytest.fixture
async def app_engine(owner_engine: AsyncEngine, test_db_env: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
def server() -> FakeImageServer:
    return FakeImageServer()


class _NotifyListener:
    def __init__(self) -> None:
        self.received: list[str] = []
        self._arrived = asyncio.Event()

    def on_notify(self, _connection, _pid, _channel, payload: str) -> None:
        self.received.append(payload)
        self._arrived.set()

    async def wait_for(self, *artwork_ids: uuid.UUID) -> None:
        wanted = {str(artwork_id) for artwork_id in artwork_ids}
        async with asyncio.timeout(5):
            while not wanted <= set(self.received):
                self._arrived.clear()
                await self._arrived.wait()


@pytest.fixture
async def listener(owner_engine: AsyncEngine) -> AsyncIterator[_NotifyListener]:
    notify_listener = _NotifyListener()
    connection = await owner_engine.connect()
    raw = await connection.get_raw_connection()
    driver_connection = raw.driver_connection
    await driver_connection.add_listener(ARTWORK_CHANNEL, notify_listener.on_notify)
    try:
        yield notify_listener
    finally:
        await driver_connection.remove_listener(ARTWORK_CHANNEL, notify_listener.on_notify)
        await connection.close()


async def _seed(owner_engine: AsyncEngine, name: str, **columns) -> uuid.UUID:
    """Una `artwork` con una fuente activa, escrita como propietario (control total)."""
    artwork_id = uuid.uuid4()
    names = ["id", "kind", *columns]
    placeholders = ", ".join(f":{column}" for column in names)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(f"INSERT INTO artwork ({', '.join(names)}) VALUES ({placeholders})"),
            {"id": artwork_id, "kind": "cover", **columns},
        )
        await connection.execute(
            text(
                "INSERT INTO artwork_source (id, artwork_id, provider, source_url_canonical, "
                "url_normalizer_version, ingest_profile_version) "
                "VALUES (gen_random_uuid(), :artwork_id, 'ytmusic', :url, 1, 1)"
            ),
            {"artwork_id": artwork_id, "url": _source_url(name)},
        )
    return artwork_id


async def _artwork_row(owner_engine: AsyncEngine, artwork_id: uuid.UUID) -> dict:
    async with owner_engine.connect() as connection:
        result = await connection.execute(
            text("SELECT * FROM artwork WHERE id = :id"), {"id": artwork_id}
        )
        return dict(result.mappings().one())


async def _source_states(owner_engine: AsyncEngine, artwork_id: uuid.UUID) -> list[tuple]:
    async with owner_engine.connect() as connection:
        result = await connection.execute(
            text(
                "SELECT source_url_canonical, state, fetched_at FROM artwork_source "
                "WHERE artwork_id = :id ORDER BY source_url_canonical"
            ),
            {"id": artwork_id},
        )
        return [tuple(row) for row in result]


async def _count(owner_engine: AsyncEngine, table: str) -> int:
    async with owner_engine.connect() as connection:
        return (await connection.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


async def _make_due(owner_engine: AsyncEngine, artwork_id: uuid.UUID) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE artwork SET next_attempt_at = now() - interval '1 second' WHERE id = :id"),
            {"id": artwork_id},
        )


async def _seconds_until_next_attempt(owner_engine: AsyncEngine, artwork_id: uuid.UUID) -> float:
    async with owner_engine.connect() as connection:
        return float(
            (
                await connection.execute(
                    text(
                        "SELECT EXTRACT(EPOCH FROM next_attempt_at - now()) "
                        "FROM artwork WHERE id = :id"
                    ),
                    {"id": artwork_id},
                )
            ).scalar_one()
        )


# --- upsert_sources -------------------------------------------------------------------


async def test_concurrent_upserts_of_the_same_new_urls_leave_one_row_each(
    app_engine: AsyncEngine, owner_engine: AsyncEngine
) -> None:
    """Índice único real + FK diferida + `unnest(CAST(... AS uuid[]))` con asyncpg."""
    store = ArtworkStore(app_engine)
    names = [f"carrera-{index}" for index in range(8)]
    refs = [SourceRef(_public_url(name), ArtworkKind.COVER) for name in names]

    results = await _bounded(
        asyncio.gather(*(store.upsert_sources(refs) for _ in range(4)))
    )

    assert len(results[0]) == len(names)
    assert all(result == results[0] for result in results)
    assert await _count(owner_engine, "artwork") == len(names)
    assert await _count(owner_engine, "artwork_source") == len(names)
    async with owner_engine.connect() as connection:
        orphans = (
            await connection.execute(
                text(
                    "SELECT count(*) FROM artwork a WHERE NOT EXISTS "
                    "(SELECT 1 FROM artwork_source s WHERE s.artwork_id = a.id)"
                )
            )
        ).scalar_one()
    assert orphans == 0


# --- claim ----------------------------------------------------------------------------


async def test_claim_skips_a_row_locked_by_another_claimer(
    app_engine: AsyncEngine, owner_engine: AsyncEngine
) -> None:
    """Con el primer reclamo sin confirmar, el segundo no espera: toma la otra fila."""
    first_id = await _seed(owner_engine, "claim-a", last_accessed_at=_hours_ago(1))
    second_id = await _seed(owner_engine, "claim-b", last_accessed_at=_hours_ago(2))
    store = ArtworkFetchStore(app_engine)

    async with app_engine.connect() as holder:
        held = (await holder.execute(_CLAIM_SQL, {"lease_seconds": 60})).first()
        assert held is not None
        assert held[0] == first_id
        claimed = await _bounded(asyncio.wait_for(store.claim_next(60), timeout=5))
        assert claimed is not None
        assert claimed.artwork_id == second_id
        assert claimed.source_urls == (_source_url("claim-b"),)
        await holder.rollback()


async def test_parallel_claimers_never_get_the_same_row(
    app_engine: AsyncEngine, owner_engine: AsyncEngine
) -> None:
    ids = {await _seed(owner_engine, f"paralelo-{index}") for index in range(6)}
    store = ArtworkFetchStore(app_engine)

    claims = await _bounded(asyncio.gather(*(store.claim_next(60) for _ in range(10))))

    claimed_ids = [claim.artwork_id for claim in claims if claim is not None]
    assert len(claimed_ids) == len(set(claimed_ids)) == len(ids)
    assert set(claimed_ids) == ids


def _hours_ago(hours: int) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


# --- paso 1 ---------------------------------------------------------------------------


async def test_step_one_writes_the_blurhash_in_a_batch_and_notifies(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    server: FakeImageServer,
    listener: _NotifyListener,
) -> None:
    store = ArtworkStore(app_engine)
    server.serve("miniatura", _jpeg((200, 40, 40), size=32))
    by_url = await store.upsert_sources([SourceRef(_public_url("miniatura"), ArtworkKind.COVER)])
    source_url = _source_url("miniatura")
    artwork_id = by_url[source_url]
    ingest = ArtworkThumbnailIngest(
        fetcher=_image_fetcher(server),
        limiter=ImageHostLimiter(),
        image_cpu=ImageCpu(),
        writer=BlurhashBatchWriter(store, flush_seconds=3600),
    )
    try:
        future = ingest.request_thumbnail(
            session_id="s1", artwork_id=artwork_id, source_url_canonical=source_url,
            kind=ArtworkKind.COVER,
        )
        in_memory = await _bounded(asyncio.shield(future))
        assert in_memory is not None
        before = await _artwork_row(owner_engine, artwork_id)
        assert before["blurhash"] is None  # R-M1: no toca la base al terminar

        await _bounded(ingest._writer.flush())  # noqa: SLF001
    finally:
        await _bounded(ingest.aclose())

    row = await _artwork_row(owner_engine, artwork_id)
    assert row["blurhash"] == in_memory
    assert row["blurhash_computed_at"] is not None
    assert row["state"] == "pending"
    assert server.requested_paths == [f"/miniatura{_THUMBNAIL_SUFFIX}"]
    await listener.wait_for(artwork_id)


# --- paso 2 ---------------------------------------------------------------------------


async def test_step_two_publishes_the_file_and_marks_the_row_available(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    server: FakeImageServer,
    listener: _NotifyListener,
    tmp_path: Path,
) -> None:
    content = _jpeg((10, 120, 200))
    server.serve("portada", content)
    artwork_id = await _seed(owner_engine, "portada")
    fetcher = _cover_fetcher(app_engine, server, tmp_path)

    assert await _bounded(fetcher.process_next()) is True

    content_hash = hashlib.sha256(content).hexdigest()
    row = await _artwork_row(owner_engine, artwork_id)
    assert row["state"] == "available"
    assert row["content_hash"] == content_hash
    assert row["mime_type"] == "image/jpeg"
    assert (row["width"], row["height"], row["byte_size"]) == (64, 64, len(content))
    assert row["blurhash"] is not None
    assert row["fetch_attempts"] == 0
    assert row["fetch_claimed_until"] is None
    published = artwork_root(tmp_path) / content_hash[0:2] / content_hash / "original.jpg"
    assert published.read_bytes() == content
    assert server.requested_paths == [f"/portada{_INGEST_SUFFIX}"]
    ((_, source_state, fetched_at),) = await _source_states(owner_engine, artwork_id)
    assert source_state == "active"
    assert fetched_at is not None
    await listener.wait_for(artwork_id)
    assert await _bounded(fetcher.process_next()) is False


# --- colapso --------------------------------------------------------------------------


async def test_identical_bytes_collapse_the_second_row_into_the_first(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    server: FakeImageServer,
    listener: _NotifyListener,
    tmp_path: Path,
) -> None:
    content = _jpeg((90, 200, 90))
    server.serve("original", content)
    server.serve("copia", content)
    survivor_id = await _seed(owner_engine, "original", last_accessed_at=_hours_ago(1))
    loser_id = await _seed(
        owner_engine, "copia", last_accessed_at=_hours_ago(2), persistence="persistent"
    )
    fetcher = _cover_fetcher(app_engine, server, tmp_path)

    assert await _bounded(fetcher.process_next()) is True  # la superviviente
    assert await _bounded(fetcher.process_next()) is True  # la perdedora colapsa
    assert await _bounded(fetcher.process_next()) is False

    survivor = await _artwork_row(owner_engine, survivor_id)
    loser = await _artwork_row(owner_engine, loser_id)
    assert loser["merged_into_id"] == survivor_id
    assert loser["content_hash"] is None
    assert loser["fetch_claimed_until"] is None
    assert survivor["merged_into_id"] is None
    assert survivor["state"] == "available"
    assert survivor["persistence"] == "persistent"  # heredada de la perdedora
    assert [state[0] for state in await _source_states(owner_engine, survivor_id)] == [
        _source_url("copia"),
        _source_url("original"),
    ]
    assert await _source_states(owner_engine, loser_id) == []
    assert await _count(owner_engine, "artwork") == 2  # nunca se borra
    await listener.wait_for(survivor_id, loser_id)


async def test_collapsing_a_row_that_already_is_an_alias_target_keeps_chains_one_hop(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    server: FakeImageServer,
    listener: _NotifyListener,
    tmp_path: Path,
) -> None:
    """R-H2: A -> B ya existe y B se funde en C: A debe acabar apuntando a C."""
    content = _jpeg((250, 250, 10))
    content_hash = hashlib.sha256(content).hexdigest()
    server.serve("b", content)
    survivor_c = await _seed(
        owner_engine, "c", content_hash=content_hash, mime_type="image/jpeg", width=64,
        height=64, byte_size=len(content), state="available",
    )
    target_b = await _seed(owner_engine, "b")
    alias_a = await _seed(owner_engine, "a")
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE artwork SET merged_into_id = :b WHERE id = :a"),
            {"a": alias_a, "b": target_b},
        )
    fetcher = _cover_fetcher(app_engine, server, tmp_path)

    assert await _bounded(fetcher.process_next()) is True

    assert (await _artwork_row(owner_engine, target_b))["merged_into_id"] == survivor_c
    assert (await _artwork_row(owner_engine, alias_a))["merged_into_id"] == survivor_c
    assert (await _artwork_row(owner_engine, survivor_c))["merged_into_id"] is None
    async with owner_engine.connect() as connection:
        two_hops = (
            await connection.execute(
                text(
                    "SELECT count(*) FROM artwork x JOIN artwork y ON x.merged_into_id = y.id "
                    "WHERE y.merged_into_id IS NOT NULL"
                )
            )
        ).scalar_one()
    assert two_hops == 0
    await listener.wait_for(survivor_c, target_b, alias_a)


# --- reintentos -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("attempts_before", "expected_delay"),
    list(enumerate(RETRY_DELAYS_SECONDS)),
)
async def test_a_server_error_schedules_the_next_attempt_with_backoff(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    server: FakeImageServer,
    tmp_path: Path,
    attempts_before: int,
    expected_delay: int,
) -> None:
    server.serve("roto", b"", status=500)
    artwork_id = await _seed(owner_engine, "roto", fetch_attempts=attempts_before)
    fetcher = _cover_fetcher(app_engine, server, tmp_path)

    assert await _bounded(fetcher.process_next()) is True

    row = await _artwork_row(owner_engine, artwork_id)
    assert row["state"] == "failed"
    assert row["fetch_attempts"] == attempts_before + 1
    assert row["fetch_claimed_until"] is None
    delay = await _seconds_until_next_attempt(owner_engine, artwork_id)
    assert expected_delay - 30 < delay <= expected_delay
    assert await _bounded(fetcher.process_next()) is False  # aún no toca


async def test_the_sixth_failed_attempt_closes_the_row_for_good(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    server: FakeImageServer,
    listener: _NotifyListener,
    tmp_path: Path,
) -> None:
    server.serve("roto", b"", status=500)
    artwork_id = await _seed(
        owner_engine, "roto", fetch_attempts=len(RETRY_DELAYS_SECONDS), state="failed"
    )
    fetcher = _cover_fetcher(app_engine, server, tmp_path)

    assert await _bounded(fetcher.process_next()) is True

    row = await _artwork_row(owner_engine, artwork_id)
    assert row["state"] == "permanently_unavailable"
    assert row["next_attempt_at"] is None
    assert [state[1] for state in await _source_states(owner_engine, artwork_id)] == ["gone"]
    await listener.wait_for(artwork_id)
    assert await _bounded(fetcher.process_next()) is False


async def test_two_consecutive_404s_on_every_source_close_the_row(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,
    server: FakeImageServer,
    listener: _NotifyListener,
    tmp_path: Path,
) -> None:
    artwork_id = await _seed(owner_engine, "perdida")  # el servidor no tiene la ruta: 404
    fetcher = _cover_fetcher(app_engine, server, tmp_path)

    assert await _bounded(fetcher.process_next()) is True
    first = await _artwork_row(owner_engine, artwork_id)
    assert first["state"] == "failed"
    assert first["fetch_attempts"] == 1

    await _make_due(owner_engine, artwork_id)
    assert await _bounded(fetcher.process_next()) is True

    row = await _artwork_row(owner_engine, artwork_id)
    assert row["state"] == "permanently_unavailable"
    assert [state[1] for state in await _source_states(owner_engine, artwork_id)] == ["gone"]
    await listener.wait_for(artwork_id)
