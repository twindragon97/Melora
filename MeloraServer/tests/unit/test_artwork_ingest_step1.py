"""Paso 1 de la ingesta de carátulas, sin base real.

La base es un doble: `_FakeDatabase` imita lo que importa del SQL (el índice único
de `artwork_source` y que `artwork` sólo se crea para las fuentes insertadas) para
comprobar la **orquestación**. Que el SQL haga eso contra PostgreSQL lo comprueba la
prueba de integración.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any
from unittest.mock import AsyncMock

import pytest

from melora.media import artwork_ingest, artwork_store
from melora.media.artwork_ingest import (
    ArtworkThumbnailIngest,
    BlurhashBatchWriter,
    thumbnail_url,
)
from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_notify import ARTWORK_CHANNEL, notify_artwork_changed
from melora.media.artwork_store import ArtworkStore, SourceRef
from melora.media.image_decode import ImageDecodeError
from melora.media.image_fetch import FetchedImage, ImageFetchError
from melora.media.image_host_limiter import ImageHostLimiter

HOST = "lh3.googleusercontent.com"


def _url(name: str) -> str:
    return f"https://{HOST}/{name}=w544-h544-l90-rj"


def _canonical(name: str, kind: str = "cover") -> str:
    return f"{kind}:https://{HOST}/{name}"


class _Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Any, ...]]:
        return self._rows


class _FakeDatabase:
    """Índice único de `artwork_source` y filas `artwork` creadas por el CTE."""

    def __init__(self) -> None:
        self.sources: dict[str, uuid.UUID] = {}
        self.artwork_ids: list[uuid.UUID] = []
        self.statements: list[str] = []
        self.begin_calls = 0
        self.connect_calls = 0

    def begin(self) -> _FakeTransaction:
        self.begin_calls += 1
        return _FakeTransaction(_FakeConnection(self))

    def connect(self) -> None:
        self.connect_calls += 1
        raise AssertionError("el upsert no puede ir en una lectura")


class _FakeTransaction:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    async def __aenter__(self) -> _FakeConnection:
        return self._connection

    async def __aexit__(self, *exc_info: object) -> bool:
        return False


class _FakeConnection:
    def __init__(self, database: _FakeDatabase) -> None:
        self._database = database

    async def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
        sql = str(statement)
        self._database.statements.append(sql)
        await asyncio.sleep(0)  # cede el turno: permite que otra llamada se intercale
        if "INSERT INTO artwork_source" in sql:
            inserted = []
            for artwork_id, url in zip(params["artwork_ids"], params["urls"], strict=True):
                if url not in self._database.sources:
                    self._database.sources[url] = artwork_id
                    self._database.artwork_ids.append(artwork_id)  # `artwork` sólo de las nuevas
                    inserted.append((artwork_id, url))
            return _Result(inserted)
        return _Result(
            [(self._database.sources[url], url) for url in params["urls"] if url in self._database.sources]
        )


class TestUpsertSources:
    async def test_duplicated_input_is_deduplicated_and_does_not_fail(self) -> None:
        database = _FakeDatabase()
        store = ArtworkStore(database)  # type: ignore[arg-type]

        result = await store.upsert_sources(
            [SourceRef(_url("a"), ArtworkKind.COVER), SourceRef(_url("a"), ArtworkKind.COVER)]
        )

        assert list(result) == [_canonical("a")]
        assert len(database.artwork_ids) == 1

    async def test_invalid_url_is_skipped_without_touching_the_database(self) -> None:
        database = _FakeDatabase()
        store = ArtworkStore(database)  # type: ignore[arg-type]

        result = await store.upsert_sources([SourceRef("https://evil.example/x=w1", ArtworkKind.COVER)])

        assert result == {}
        assert database.begin_calls == 0

    async def test_concurrent_upserts_of_the_same_new_url_create_no_orphan(self) -> None:
        database = _FakeDatabase()
        store = ArtworkStore(database)  # type: ignore[arg-type]
        refs = [SourceRef(_url("same"), ArtworkKind.COVER)]

        first, second = await asyncio.gather(store.upsert_sources(refs), store.upsert_sources(refs))

        assert first == second
        assert len(database.artwork_ids) == 1
        assert set(first.values()) == set(database.artwork_ids)
        assert len(database.sources) == 1

    async def test_collided_urls_are_reread_in_a_second_statement(self) -> None:
        database = _FakeDatabase()
        store = ArtworkStore(database)  # type: ignore[arg-type]
        await store.upsert_sources([SourceRef(_url("old"), ArtworkKind.COVER)])
        database.statements.clear()

        result = await store.upsert_sources(
            [SourceRef(_url("old"), ArtworkKind.COVER), SourceRef(_url("new"), ArtworkKind.COVER)]
        )

        assert len(result) == 2
        assert result[_canonical("old")] == database.sources[_canonical("old")]
        assert len(database.statements) == 2
        assert len(database.artwork_ids) == 2

    async def test_ids_are_random_uuid4_and_the_write_uses_its_own_transaction(self) -> None:
        database = _FakeDatabase()
        store = ArtworkStore(database)  # type: ignore[arg-type]

        first = await store.upsert_sources([SourceRef(_url("x"), ArtworkKind.COVER)])
        other_database = _FakeDatabase()
        second = await ArtworkStore(other_database).upsert_sources(  # type: ignore[arg-type]
            [SourceRef(_url("x"), ArtworkKind.COVER)]
        )

        artwork_id = first[_canonical("x")]
        assert artwork_id.version == 4
        assert artwork_id != second[_canonical("x")]
        assert database.begin_calls == 1
        assert database.connect_calls == 0

    def test_statement_inserts_the_source_first_and_the_artwork_only_for_inserted_sources(
        self,
    ) -> None:
        sql = re.sub(r"\s+", " ", str(artwork_store._INSERT_SOURCES_SQL))

        assert sql.index("INSERT INTO artwork_source") < sql.index("INSERT INTO artwork (")
        assert "ON CONFLICT (provider, source_url_canonical) DO NOTHING" in sql
        assert "JOIN new_source" in sql


class _FakeFetcher:
    def __init__(self) -> None:
        self.urls: list[str] = []
        self.error: ImageFetchError | None = None
        self.gate: asyncio.Event | None = None

    async def fetch(self, url: str, *, kind: str) -> FetchedImage:
        self.urls.append(url)
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return FetchedImage(content=b"x", content_type="image/jpeg", final_url=url)


def _make_ingest(
    monkeypatch: pytest.MonkeyPatch,
    fetcher: _FakeFetcher,
    *,
    limiter: ImageHostLimiter | None = None,
    writer: BlurhashBatchWriter | None = None,
    **options: Any,
) -> ArtworkThumbnailIngest:
    async def fake_decode(image_cpu: object, content: bytes, content_type: str, kind: str) -> Any:
        return type("Decoded", (), {"blurhash": "L6PZfSi_.AyE_3t7t7R**0o#DgR4"})()

    monkeypatch.setattr(artwork_ingest, "decode_artwork", fake_decode)
    return ArtworkThumbnailIngest(
        fetcher=fetcher,  # type: ignore[arg-type]
        limiter=limiter or ImageHostLimiter(),
        image_cpu=object(),  # type: ignore[arg-type]
        writer=writer or BlurhashBatchWriter(AsyncMock()),
        **options,
    )


def _request(ingest: ArtworkThumbnailIngest, name: str, session: str = "s1") -> tuple[uuid.UUID, Any]:
    artwork_id = uuid.uuid4()
    future = ingest.request_thumbnail(
        session_id=session,
        artwork_id=artwork_id,
        source_url_canonical=_canonical(name),
        kind=ArtworkKind.COVER,
    )
    return artwork_id, future


class TestThumbnailIngest:
    def test_thumbnail_url_rewrites_the_suffix_by_kind(self) -> None:
        assert thumbnail_url(_canonical("a"), ArtworkKind.COVER) == f"https://{HOST}/a=w32-h32-l90-rj"
        assert (
            thumbnail_url(_canonical("a", "artist"), ArtworkKind.ARTIST)
            == f"https://{HOST}/a=w32-h32-p-l90-rj"
        )

    async def test_blurhash_is_returned_from_memory_and_handed_to_the_writer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = BlurhashBatchWriter(AsyncMock())
        ingest = _make_ingest(monkeypatch, _FakeFetcher(), writer=writer)

        artwork_id, future = _request(ingest, "a")

        assert await future == "L6PZfSi_.AyE_3t7t7R**0o#DgR4"
        assert writer._pending == {artwork_id: "L6PZfSi_.AyE_3t7t7R**0o#DgR4"}

    async def test_single_flight_per_artwork_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fetcher = _FakeFetcher()
        fetcher.gate = asyncio.Event()
        ingest = _make_ingest(monkeypatch, fetcher)
        artwork_id = uuid.uuid4()

        def ask(session: str) -> Any:
            return ingest.request_thumbnail(
                session_id=session,
                artwork_id=artwork_id,
                source_url_canonical=_canonical("a"),
                kind=ArtworkKind.COVER,
            )

        first, second = ask("s1"), ask("s2")
        await asyncio.sleep(0.01)
        fetcher.gate.set()

        assert first is second
        assert await first is not None
        assert len(fetcher.urls) == 1

    async def test_queue_drops_the_oldest_when_full(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fetcher = _FakeFetcher()
        fetcher.gate = asyncio.Event()
        ingest = _make_ingest(monkeypatch, fetcher, max_pending=2, concurrency=1)
        _, in_flight = _request(ingest, "in_flight")
        await asyncio.sleep(0.01)  # el único trabajador ya la tiene: sale de la cola
        _, oldest = _request(ingest, "oldest")
        _, middle = _request(ingest, "middle")
        _, newest = _request(ingest, "newest")  # cola llena: descarta `oldest`

        assert await asyncio.wait_for(oldest, 1.0) is None
        assert not middle.done() and not newest.done()
        fetcher.gate.set()
        assert await middle is not None
        assert await newest is not None
        assert await in_flight is not None
        assert not any("oldest" in url for url in fetcher.urls)

    async def test_per_session_cap_does_not_enqueue_the_excess(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fetcher = _FakeFetcher()
        fetcher.gate = asyncio.Event()
        ingest = _make_ingest(monkeypatch, fetcher, max_per_session=2)

        _, first = _request(ingest, "a")
        _, second = _request(ingest, "b")
        _, over_cap = _request(ingest, "c")
        _, other_session = _request(ingest, "d", session="s2")

        assert over_cap.done() and over_cap.result() is None
        assert not first.done() and not second.done() and not other_session.done()
        fetcher.gate.set()
        await asyncio.gather(first, second, other_session)
        assert len(fetcher.urls) == 3
        _, after = _request(ingest, "e")  # el cupo de la sesión se liberó
        assert await after is not None

    @pytest.mark.parametrize("status", [429, 403, 503])
    async def test_throttled_response_is_reported_to_the_limiter(
        self, monkeypatch: pytest.MonkeyPatch, status: int
    ) -> None:
        fetcher = _FakeFetcher()
        fetcher.error = ImageFetchError("bad_status", status)
        limiter = ImageHostLimiter()
        ingest = _make_ingest(monkeypatch, fetcher, limiter=limiter)

        _, future = _request(ingest, "a")

        assert await future is None
        assert limiter._remaining_brake(HOST) > 0.0

    async def test_other_failures_do_not_brake_the_host(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fetcher = _FakeFetcher()
        fetcher.error = ImageFetchError("bad_status", 404)
        limiter = ImageHostLimiter()
        ingest = _make_ingest(monkeypatch, fetcher, limiter=limiter)

        _, future = _request(ingest, "a")

        assert await future is None
        assert limiter._remaining_brake(HOST) == 0.0

    async def test_decode_error_leaves_the_row_without_blurhash_and_without_a_write(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = BlurhashBatchWriter(AsyncMock())
        ingest = _make_ingest(monkeypatch, _FakeFetcher(), writer=writer)

        async def broken_decode(*args: object) -> Any:
            raise ImageDecodeError("corrupt")

        monkeypatch.setattr(artwork_ingest, "decode_artwork", broken_decode)
        artwork_id, future = _request(ingest, "a")

        assert await future is None
        assert writer._pending == {}
        assert ingest.has_failed_recently(artwork_id)

    async def test_braked_host_returns_none_without_downloading(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fetcher = _FakeFetcher()
        limiter = ImageHostLimiter()
        limiter.report_throttled(HOST)
        ingest = _make_ingest(monkeypatch, fetcher, limiter=limiter)

        _, future = _request(ingest, "a")

        assert await future is None
        assert fetcher.urls == []


class TestBatchWriter:
    async def test_flush_writes_the_whole_batch_in_one_call(self) -> None:
        store = AsyncMock()
        writer = BlurhashBatchWriter(store, batch_size=50)
        ids = [uuid.uuid4() for _ in range(3)]
        for artwork_id in ids:
            writer.submit(artwork_id, "hash")

        await writer.flush()

        store.write_blurhashes.assert_awaited_once_with(dict.fromkeys(ids, "hash"))

    async def test_a_full_batch_is_flushed_before_the_timer(self) -> None:
        store = AsyncMock()
        writer = BlurhashBatchWriter(store, flush_seconds=60.0, batch_size=2)
        writer.start()
        writer.submit(uuid.uuid4(), "a")
        writer.submit(uuid.uuid4(), "b")
        await asyncio.sleep(0.05)

        store.write_blurhashes.assert_awaited_once()
        await writer.aclose()

    async def test_the_timer_flushes_a_partial_batch(self) -> None:
        store = AsyncMock()
        writer = BlurhashBatchWriter(store, flush_seconds=0.02, batch_size=50)
        writer.start()
        writer.submit(uuid.uuid4(), "a")
        await asyncio.sleep(0.1)

        store.write_blurhashes.assert_awaited_once()
        await writer.aclose()


class _RecordingConnection:
    def __init__(self, changed: list[uuid.UUID]) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._changed = changed

    async def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
        self.calls.append((str(statement), params))
        if "UPDATE artwork" in str(statement):
            return _Result([(artwork_id,) for artwork_id in self._changed])
        return _Result([])


class _OneConnectionEngine:
    def __init__(self, connection: _RecordingConnection) -> None:
        self._connection = connection

    def begin(self) -> _FakeTransaction:
        return _FakeTransaction(self._connection)  # type: ignore[arg-type]


class TestNotify:
    async def test_notify_is_emitted_in_the_same_transaction_once_the_blurhash_is_written(
        self,
    ) -> None:
        written = uuid.uuid4()
        skipped = uuid.uuid4()
        connection = _RecordingConnection([written])
        store = ArtworkStore(_OneConnectionEngine(connection))  # type: ignore[arg-type]

        changed = await store.write_blurhashes({written: "h1", skipped: "h2"})

        assert changed == [written]
        assert len(connection.calls) == 2
        assert "UPDATE artwork" in connection.calls[0][0]
        assert "pg_notify" in connection.calls[1][0]
        assert connection.calls[1][1] == {"channel": ARTWORK_CHANNEL, "artwork_ids": [str(written)]}

    async def test_nothing_changed_emits_nothing(self) -> None:
        connection = _RecordingConnection([])
        store = ArtworkStore(_OneConnectionEngine(connection))  # type: ignore[arg-type]

        await store.write_blurhashes({uuid.uuid4(): "h"})

        assert len(connection.calls) == 1

    async def test_notify_deduplicates_ids_and_ignores_an_empty_list(self) -> None:
        connection = _RecordingConnection([])
        artwork_id = uuid.uuid4()

        await notify_artwork_changed(connection, [])  # type: ignore[arg-type]
        await notify_artwork_changed(connection, [artwork_id, artwork_id])  # type: ignore[arg-type]

        assert len(connection.calls) == 1
        assert connection.calls[0][1]["artwork_ids"] == [str(artwork_id)]
