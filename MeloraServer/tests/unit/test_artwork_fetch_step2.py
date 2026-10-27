"""Paso 2 de la ingesta de carátulas (m27-artwork §1.5, S5a), sin base ni red reales.

La base y el cliente HTTP son dobles: se comprueba la **orquestación** (qué se pide, qué se
escribe, qué se anota) y el texto de las sentencias. Que `FOR UPDATE SKIP LOCKED` excluya de
verdad a dos reclamadores es de PostgreSQL y lo comprueba la prueba de integración.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from melora.media import artwork_fetch_store, artwork_files, artwork_ingest
from melora.media.artwork_fetch_store import (
    ArtworkFetchStore,
    ClaimedArtwork,
    PublishedOriginal,
    PublishOutcome,
    StorageUsage,
)
from melora.media.artwork_files import (
    InvalidArtworkPathError,
    original_path,
    sweep_orphan_temp_files,
    write_temp_file,
)
from melora.media.artwork_ingest import (
    BUDGET_REFUSAL_DELAY_SECONDS,
    RETRY_DELAYS_SECONDS,
    ArtworkFetcher,
    ArtworkStorageLimits,
    BlurhashBatchWriter,
    ingest_url,
    thumbnail_url,
)
from melora.media.artwork_models import ArtworkKind
from melora.media.image_decode import DecodedArtwork, ImageDecodeError
from melora.media.image_fetch import FetchedImage, ImageFetchError
from melora.media.image_host_limiter import ImageHostBrakedError, ImageSlotClass

HOST = "lh3.googleusercontent.com"
SOURCE = f"cover:https://{HOST}/abc"
JPEG_BYTES = b"\xff\xd8 fake jpeg \xff\xd9"
GIB = 1024**3
LIMITS = ArtworkStorageLimits(storage_budget_bytes=10 * GIB, min_free_bytes=GIB)


def _claim(attempts: int = 0, sources: tuple[str, ...] = (SOURCE,)) -> ClaimedArtwork:
    return ClaimedArtwork(
        artwork_id=uuid.uuid4(),
        kind=ArtworkKind.COVER,
        fetch_attempts=attempts,
        has_blurhash=False,
        source_urls=sources,
    )


class _FakeStore:
    """Dobla `ArtworkFetchStore`: dispensa cada fila una vez y anota las llamadas."""

    def __init__(self, claims: list[ClaimedArtwork] | None = None) -> None:
        self.claims = list(claims or [])
        self.calls: list[tuple[str, Any]] = []
        self.usage = StorageUsage(total_bytes=0, persistent_bytes=0)
        self.hash_owner: uuid.UUID | None = None
        self.publish_outcome = PublishOutcome.PUBLISHED
        self.collapse_result = True

    async def claim_next(self, lease_seconds: int) -> ClaimedArtwork | None:
        await asyncio.sleep(0)
        if not self.claims:
            return None
        claim = self.claims.pop(0)
        self.calls.append(("claim", claim.artwork_id))
        return claim

    async def storage_usage(self) -> StorageUsage:
        return self.usage

    async def find_hash_owner(self, artwork_id: uuid.UUID, content_hash: str) -> uuid.UUID | None:
        return self.hash_owner

    async def publish(
        self, artwork_id: uuid.UUID, source: str, original: PublishedOriginal
    ) -> PublishOutcome:
        self.calls.append(("publish", original))
        return self.publish_outcome

    async def collapse_into(self, loser_id: uuid.UUID, survivor_id: uuid.UUID) -> bool:
        self.calls.append(("collapse", (loser_id, survivor_id)))
        return self.collapse_result

    async def defer(self, artwork_id: uuid.UUID, delay_seconds: int) -> None:
        self.calls.append(("defer", delay_seconds))

    async def record_failure(self, artwork_id: uuid.UUID, attempts: int, delay: int) -> None:
        self.calls.append(("failure", (attempts, delay)))

    async def mark_permanently_unavailable(self, artwork_id: uuid.UUID, attempts: int) -> None:
        self.calls.append(("permanent", attempts))

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


class _FakeSlot:
    async def __aenter__(self) -> _FakeSlot:
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False


class _FakeLimiter:
    def __init__(self) -> None:
        self.throttled: list[str] = []
        self.successes: list[str] = []
        self.slot_classes: list[ImageSlotClass] = []
        self.braked_for: float | None = None

    async def acquire(self, slot_class: ImageSlotClass, host: str) -> _FakeSlot:
        self.slot_classes.append(slot_class)
        if self.braked_for is not None:
            raise ImageHostBrakedError(host, self.braked_for)
        return _FakeSlot()

    def report_throttled(self, host: str) -> None:
        self.throttled.append(host)

    def report_success(self, host: str) -> None:
        self.successes.append(host)


class _FakeFetcher:
    def __init__(self) -> None:
        self.urls: list[str] = []
        self.errors: list[ImageFetchError] = []
        self.calls_log: list[tuple[str, Any]] | None = None
        self.gate: asyncio.Event | None = None

    async def fetch(self, url: str, *, kind: str) -> FetchedImage:
        self.urls.append(url)
        if self.calls_log is not None:
            self.calls_log.append(("fetch", url))
        if self.gate is not None:
            await self.gate.wait()
        if self.errors:
            raise self.errors.pop(0)
        return FetchedImage(content=JPEG_BYTES, content_type="image/jpeg", final_url=url)


class _InlineImageCpu:
    async def run(self, function: Callable[..., Any], *args: Any) -> Any:
        return function(*args)


class _Harness:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.store = _FakeStore()
        self.limiter = _FakeLimiter()
        self.fetcher = _FakeFetcher()
        self.free_bytes = 100 * GIB
        self.decode_error: ImageDecodeError | None = None
        self.decoded = DecodedArtwork("JPEG", "jpg", 1280, 1280, "L6PZfSi_.AyE_3t7t7R**0o#DgR4")
        self.limits = LIMITS

        async def fake_decode(image_cpu: object, content: bytes, content_type: str, kind: str) -> Any:
            if self.decode_error is not None:
                raise self.decode_error
            return self.decoded

        monkeypatch.setattr(artwork_ingest, "decode_artwork", fake_decode)

    def build(self, **options: Any) -> ArtworkFetcher:
        return ArtworkFetcher(
            store=self.store,  # type: ignore[arg-type]
            fetcher=self.fetcher,  # type: ignore[arg-type]
            limiter=self.limiter,  # type: ignore[arg-type]
            image_cpu=_InlineImageCpu(),  # type: ignore[arg-type]
            artwork_root=self.root / "artwork",
            limits=self.limits,
            free_bytes=lambda path: self.free_bytes,
            **options,
        )

    async def process(self, claim: ClaimedArtwork) -> None:
        self.store.claims.append(claim)
        await asyncio.wait_for(self.build().process_next(), timeout=5)

    def published_files(self) -> list[Path]:
        return [path for path in (self.root / "artwork").rglob("original.*")]

    def temp_files(self) -> list[Path]:
        temp_directory = self.root / "artwork" / ".tmp"
        return list(temp_directory.iterdir()) if temp_directory.exists() else []


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Harness:
    return _Harness(tmp_path, monkeypatch)


class TestIngestUrl:
    def test_cover_asks_for_1280_with_the_ingest_profile(self) -> None:
        assert ingest_url(SOURCE, ArtworkKind.COVER) == f"https://{HOST}/abc=w1280-h1280-l90-rj"

    def test_artist_adds_the_p_flag(self) -> None:
        url = ingest_url(f"artist:https://{HOST}/abc", ArtworkKind.ARTIST)
        assert url == f"https://{HOST}/abc=w1280-h1280-p-l90-rj"

    def test_thumbnail_suffix_is_untouched(self) -> None:
        assert thumbnail_url(SOURCE, ArtworkKind.COVER).endswith("=w32-h32-l90-rj")

    async def test_the_fetch_uses_the_ingest_url_and_the_cover_slot_class(
        self, harness: _Harness
    ) -> None:
        await harness.process(_claim())

        assert harness.fetcher.urls == [f"https://{HOST}/abc=w1280-h1280-l90-rj"]
        assert harness.limiter.slot_classes == [ImageSlotClass.COVER]


class _Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def first(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[tuple[Any, ...]]:
        return self._rows

    def one(self) -> tuple[Any, ...]:
        return self._rows[0]


class _Transaction:
    def __init__(self, rows_by_marker: dict[str, list[tuple[Any, ...]]]) -> None:
        self.statements: list[str] = []
        self.params: list[dict[str, Any]] = []
        self.is_closed = False
        self._rows_by_marker = rows_by_marker

    async def __aenter__(self) -> _Transaction:
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        self.is_closed = True
        return False

    def begin_nested(self) -> _Transaction:
        return _Transaction({})

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = re.sub(r"\s+", " ", str(statement))
        self.statements.append(sql)
        self.params.append(params or {})
        for marker, rows in self._rows_by_marker.items():
            if marker in sql:
                return _Result(rows)
        return _Result([])


class _Engine:
    def __init__(self, rows_by_marker: dict[str, list[tuple[Any, ...]]] | None = None) -> None:
        self.transactions: list[_Transaction] = []
        self._rows_by_marker = rows_by_marker or {}

    def begin(self) -> _Transaction:
        transaction = _Transaction(self._rows_by_marker)
        self.transactions.append(transaction)
        return transaction

    def connect(self) -> _Transaction:
        return self.begin()


class TestClaimSql:
    def test_reclaimable_condition_and_skip_locked(self) -> None:
        sql = re.sub(r"\s+", " ", str(artwork_fetch_store._CLAIM_SQL))

        assert "state IN ('pending', 'failed')" in sql
        assert "merged_into_id IS NULL" in sql
        # `next_attempt_at` es NULL en una fila nueva: sin esto nunca se reclamaría.
        assert "(next_attempt_at IS NULL OR next_attempt_at <= now())" in sql
        assert "(fetch_claimed_until IS NULL OR fetch_claimed_until < now())" in sql
        assert "ORDER BY last_accessed_at DESC" in sql
        assert "FOR UPDATE SKIP LOCKED" in sql
        assert "fetch_claimed_until = now() + make_interval(secs => :lease_seconds)" in sql

    async def test_claim_is_one_short_transaction_with_the_60_second_lease(self) -> None:
        artwork_id = uuid.uuid4()
        engine = _Engine(
            {
                "FOR UPDATE SKIP LOCKED": [(artwork_id, "cover", 2, True)],
                "FROM artwork_source": [(SOURCE,)],
            }
        )

        claim = await ArtworkFetchStore(engine).claim_next(60)  # type: ignore[arg-type]

        assert claim == ClaimedArtwork(artwork_id, ArtworkKind.COVER, 2, True, (SOURCE,))
        assert len(engine.transactions) == 1
        assert engine.transactions[0].is_closed
        assert engine.transactions[0].params[0] == {"lease_seconds": 60}

    async def test_nothing_to_claim_returns_none(self) -> None:
        engine = _Engine()
        assert await ArtworkFetchStore(engine).claim_next(60) is None  # type: ignore[arg-type]

    async def test_the_claim_transaction_is_closed_before_downloading(
        self, harness: _Harness
    ) -> None:
        log: list[tuple[str, Any]] = harness.store.calls
        harness.fetcher.calls_log = log
        harness.store.claims.append(_claim())

        await harness.build().process_next()

        assert harness.store.names()[:2] == ["claim", "fetch"]

    async def test_two_workers_process_each_claimed_row_exactly_once(
        self, harness: _Harness
    ) -> None:
        claims = [_claim(sources=(f"cover:https://{HOST}/r{index}",)) for index in range(3)]
        harness.store.claims.extend(claims)
        fetcher = harness.build(workers=2, idle_seconds=0.01)

        fetcher.start()
        try:
            async with asyncio.timeout(5):
                while len(harness.fetcher.urls) < 3 or harness.store.names().count("publish") < 3:
                    await asyncio.sleep(0.01)
        finally:
            await fetcher.aclose()

        assert sorted(harness.fetcher.urls) == sorted(
            ingest_url(source, ArtworkKind.COVER) for claim in claims for source in claim.source_urls
        )


class TestPublishing:
    async def test_original_goes_to_the_hash_path_with_the_detected_extension(
        self, harness: _Harness
    ) -> None:
        # El `Content-Type` dice JPEG pero el formato detectado manda en la extensión.
        harness.decoded = DecodedArtwork("WEBP", "webp", 640, 640, "L6PZfSi_.AyE_3t7t7R**0o#DgR4")
        await harness.process(_claim())

        content_hash = artwork_ingest._sha256_hex(JPEG_BYTES)
        destination = harness.root / "artwork" / content_hash[:2] / content_hash / "original.webp"
        assert destination.read_bytes() == JPEG_BYTES
        assert harness.published_files() == [destination]
        assert harness.temp_files() == []

    async def test_publish_records_the_hash_mime_and_size(self, harness: _Harness) -> None:
        await harness.process(_claim())

        (_, original), = [call for call in harness.store.calls if call[0] == "publish"]
        assert original.content_hash == artwork_ingest._sha256_hex(JPEG_BYTES)
        assert original.mime_type == "image/jpeg"
        assert (original.width, original.byte_size) == (1280, len(JPEG_BYTES))

    async def test_a_wrong_existing_destination_is_replaced_by_the_downloaded_content(
        self, harness: _Harness
    ) -> None:
        content_hash = artwork_ingest._sha256_hex(JPEG_BYTES)
        existing = original_path(harness.root / "artwork", content_hash, "jpg")
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"sentinel")

        await harness.process(_claim())

        assert existing.read_bytes() == JPEG_BYTES
        assert harness.temp_files() == []

    async def test_a_duplicate_hash_collapses_without_writing_anything(
        self, harness: _Harness
    ) -> None:
        survivor = uuid.uuid4()
        harness.store.hash_owner = survivor
        claim = _claim()

        await harness.process(claim)

        assert harness.store.names() == ["claim", "collapse"]
        assert harness.store.calls[-1] == ("collapse", (claim.artwork_id, survivor))
        assert harness.published_files() == []

    async def test_a_duplicate_hash_found_by_the_unique_index_also_collapses(
        self, harness: _Harness
    ) -> None:
        harness.store.publish_outcome = PublishOutcome.DUPLICATE_HASH
        harness.store.hash_owner = None
        survivor = uuid.uuid4()

        async def owner_appears(artwork_id: uuid.UUID, content_hash: str) -> uuid.UUID | None:
            return survivor if harness.store.names().count("publish") else None

        harness.store.find_hash_owner = owner_appears  # type: ignore[method-assign]

        await harness.process(_claim())

        assert harness.store.names()[-1] == "collapse"
        assert harness.store.calls[-1][1][1] == survivor

    async def test_a_collapse_that_cannot_happen_defers_the_row(self, harness: _Harness) -> None:
        harness.store.hash_owner = uuid.uuid4()
        harness.store.collapse_result = False

        await harness.process(_claim())

        assert harness.store.names() == ["claim", "collapse", "defer"]

    async def test_an_undecodable_cover_consumes_an_attempt(self, harness: _Harness) -> None:
        harness.decode_error = ImageDecodeError("corrupt")

        await harness.process(_claim(attempts=0))

        assert ("failure", (1, RETRY_DELAYS_SECONDS[0])) in harness.store.calls
        assert harness.published_files() == []


class TestPathValidation:
    HASH = "ab" * 32

    def test_valid_hash_builds_the_documented_path(self, tmp_path: Path) -> None:
        assert original_path(tmp_path, self.HASH, "png") == tmp_path / "ab" / self.HASH / "original.png"

    @pytest.mark.parametrize(
        "bad_hash",
        [
            "../" + "a" * 61,
            "AB" * 32,
            "ab" * 31,
            "ab" * 32 + "\n",
            "ab" * 32 + "a",
            "",
            "ab/" + "a" * 61,
        ],
    )
    def test_invalid_hash_never_builds_a_path(self, tmp_path: Path, bad_hash: str) -> None:
        with pytest.raises(InvalidArtworkPathError):
            original_path(tmp_path, bad_hash, "jpg")

    @pytest.mark.parametrize("bad_extension", ["php", "JPG", "jpg/..", "", "gif", ".jpg"])
    def test_extension_outside_the_closed_list_is_rejected(
        self, tmp_path: Path, bad_extension: str
    ) -> None:
        with pytest.raises(InvalidArtworkPathError):
            original_path(tmp_path, self.HASH, bad_extension)


class TestTempFiles:
    def test_temp_file_lives_in_the_artwork_tree_with_a_random_name(self, tmp_path: Path) -> None:
        first = write_temp_file(tmp_path, b"one")
        second = write_temp_file(tmp_path, b"two")

        assert first != second
        assert first.parent == tmp_path / ".tmp"
        assert first.name.startswith(".tmp-")
        assert first.read_bytes() == b"one"

    def test_temp_file_is_opened_exclusively(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(artwork_files.secrets, "token_hex", lambda size: "fixed")
        write_temp_file(tmp_path, b"one")

        with pytest.raises(FileExistsError):
            write_temp_file(tmp_path, b"two")
        assert (tmp_path / ".tmp" / ".tmp-fixed").read_bytes() == b"one"

    def test_startup_sweep_removes_orphan_temp_files_and_nothing_else(self, tmp_path: Path) -> None:
        orphan = write_temp_file(tmp_path, b"orphan")
        other_orphan = write_temp_file(tmp_path, b"orphan too")
        stranger = tmp_path / ".tmp" / "keep-me"
        stranger.write_bytes(b"not ours")
        published = tmp_path / "ab" / ("ab" * 32) / "original.jpg"
        published.parent.mkdir(parents=True)
        published.write_bytes(b"published")

        removed = sweep_orphan_temp_files(tmp_path)

        assert removed == 2
        assert not orphan.exists() and not other_orphan.exists()
        assert stranger.exists() and published.exists()

    def test_sweep_without_a_temp_directory_is_a_no_op(self, tmp_path: Path) -> None:
        assert sweep_orphan_temp_files(tmp_path) == 0

    async def test_the_fetcher_sweeps_on_start_and_stops_cleanly(
        self, harness: _Harness
    ) -> None:
        orphan = write_temp_file(harness.root / "artwork", b"orphan")
        fetcher = harness.build(workers=2, idle_seconds=0.01)

        fetcher.start()
        assert not orphan.exists()
        tasks = list(fetcher._tasks)
        await asyncio.wait_for(fetcher.aclose(), timeout=5)

        assert tasks and all(task.done() for task in tasks)
        assert fetcher._tasks == []


class TestBudget:
    async def test_budget_exceeded_refuses_before_publishing(self, harness: _Harness) -> None:
        harness.store.usage = StorageUsage(total_bytes=5 * GIB, persistent_bytes=0)

        await harness.process(_claim(attempts=2))

        assert harness.store.names() == ["claim", "defer"]
        assert harness.store.calls[-1] == ("defer", BUDGET_REFUSAL_DELAY_SECONDS)
        assert harness.published_files() == []
        assert harness.temp_files() == []

    async def test_the_derivatives_factor_counts_in_the_budget(self, harness: _Harness) -> None:
        # 4 GiB de originales, por 2, más el nuevo cabe en 10 GiB; con 5 GiB ya no.
        harness.store.usage = StorageUsage(total_bytes=4 * GIB, persistent_bytes=0)
        await harness.process(_claim())
        assert "publish" in harness.store.names()

    async def test_low_free_space_refuses_even_with_budget_left(self, harness: _Harness) -> None:
        harness.free_bytes = GIB + len(JPEG_BYTES) - 1

        await harness.process(_claim())

        assert "publish" not in harness.store.names()
        assert harness.store.calls[-1] == ("defer", BUDGET_REFUSAL_DELAY_SECONDS)
        assert harness.published_files() == []

    async def test_a_refusal_does_not_consume_an_attempt(self, harness: _Harness) -> None:
        harness.store.usage = StorageUsage(total_bytes=6 * GIB, persistent_bytes=0)

        await harness.process(_claim(attempts=3))

        assert "failure" not in harness.store.names()
        assert "permanent" not in harness.store.names()

    async def test_persistent_over_80_percent_warns(
        self, harness: _Harness, caplog: pytest.LogCaptureFixture
    ) -> None:
        harness.store.usage = StorageUsage(total_bytes=GIB, persistent_bytes=9 * GIB // 2)

        with caplog.at_level("WARNING", logger=artwork_ingest.logger.name):
            await harness.process(_claim())

        assert any("persistentes" in record.getMessage() for record in caplog.records)


class TestRetries:
    @pytest.mark.parametrize("attempts_before", [0, 1, 2, 3, 4])
    async def test_failure_backs_off_with_the_specified_delay(
        self, harness: _Harness, attempts_before: int
    ) -> None:
        harness.fetcher.errors = [ImageFetchError("bad_status", 500)]

        await harness.process(_claim(attempts=attempts_before))

        expected_delay = (60, 300, 1800, 7200, 43200)[attempts_before]
        assert harness.store.calls[-1] == ("failure", (attempts_before + 1, expected_delay))

    async def test_the_sixth_failure_is_permanent(self, harness: _Harness) -> None:
        harness.fetcher.errors = [ImageFetchError("transport_error")]

        await harness.process(_claim(attempts=5))

        assert harness.store.calls[-1] == ("permanent", 6)
        assert "failure" not in harness.store.names()

    async def test_two_consecutive_404_on_all_sources_are_permanent(
        self, harness: _Harness
    ) -> None:
        claim = _claim(sources=(SOURCE, f"cover:https://{HOST}/other"))
        fetcher = harness.build()
        for _ in range(2):
            harness.store.claims.append(claim)
            harness.fetcher.errors = [ImageFetchError("bad_status", 404)] * 2
            await fetcher.process_next()

        assert harness.store.names()[-1] == "permanent"
        assert harness.store.names().count("failure") == 1

    async def test_a_404_on_one_source_and_a_500_on_another_is_not_a_404_streak(
        self, harness: _Harness
    ) -> None:
        claim = _claim(sources=(SOURCE, f"cover:https://{HOST}/other"))
        fetcher = harness.build()
        for _ in range(2):
            harness.store.claims.append(claim)
            harness.fetcher.errors = [ImageFetchError("bad_status", 404), ImageFetchError("bad_status", 500)]
            await fetcher.process_next()

        assert "permanent" not in harness.store.names()

    async def test_a_second_source_that_answers_publishes(self, harness: _Harness) -> None:
        harness.fetcher.errors = [ImageFetchError("bad_status", 404)]

        await harness.process(_claim(sources=(SOURCE, f"cover:https://{HOST}/other")))

        assert len(harness.fetcher.urls) == 2
        assert harness.store.names()[-1] == "publish"

    async def test_a_row_without_live_sources_is_permanent(self, harness: _Harness) -> None:
        await harness.process(_claim(sources=()))

        assert harness.store.calls[-1] == ("permanent", 1)
        assert harness.fetcher.urls == []


class TestLimiterReports:
    @pytest.mark.parametrize("status", [429, 403, 500, 503])
    async def test_throttling_statuses_are_reported(self, harness: _Harness, status: int) -> None:
        harness.fetcher.errors = [ImageFetchError("bad_status", status)]

        await harness.process(_claim())

        assert harness.limiter.throttled == [HOST]
        assert harness.limiter.successes == []

    async def test_a_404_is_not_throttling(self, harness: _Harness) -> None:
        harness.fetcher.errors = [ImageFetchError("bad_status", 404)]

        await harness.process(_claim())

        assert harness.limiter.throttled == []

    async def test_success_is_reported(self, harness: _Harness) -> None:
        await harness.process(_claim())

        assert harness.limiter.successes == [HOST]
        assert harness.limiter.throttled == []

    async def test_a_braked_host_defers_without_consuming_an_attempt(
        self, harness: _Harness
    ) -> None:
        harness.limiter.braked_for = 120.4

        await harness.process(_claim(attempts=2))

        assert harness.store.calls[-1] == ("defer", 121)
        assert harness.fetcher.urls == []


class TestNotifyOnFinalState:
    PUBLISHED = PublishedOriginal("ab" * 32, "image/jpeg", 1280, 1280, 10, "L6PZfSi_.AyE_3t7t7R**0o#DgR4")

    async def test_publish_notifies_in_the_same_transaction_as_the_update(self) -> None:
        engine = _Engine()
        artwork_id = uuid.uuid4()

        outcome = await ArtworkFetchStore(engine).publish(  # type: ignore[arg-type]
            artwork_id, SOURCE, self.PUBLISHED
        )

        assert outcome is PublishOutcome.PUBLISHED
        assert len(engine.transactions) == 1
        statements = engine.transactions[0].statements
        assert any("state = 'available'" in sql for sql in statements)
        assert any("pg_notify" in sql for sql in statements)
        assert engine.transactions[0].params[-1]["artwork_ids"] == [str(artwork_id)]

    async def test_permanently_unavailable_notifies_in_the_same_transaction(self) -> None:
        engine = _Engine()

        await ArtworkFetchStore(engine).mark_permanently_unavailable(  # type: ignore[arg-type]
            uuid.uuid4(), 6
        )

        assert len(engine.transactions) == 1
        statements = engine.transactions[0].statements
        assert any("permanently_unavailable" in sql for sql in statements)
        assert any("state = 'gone'" in sql for sql in statements)
        assert any("pg_notify" in sql for sql in statements)

    async def test_intermediate_states_do_not_notify(self) -> None:
        engine = _Engine()
        store = ArtworkFetchStore(engine)  # type: ignore[arg-type]

        await store.defer(uuid.uuid4(), 1800)
        await store.record_failure(uuid.uuid4(), 1, 60)

        assert not any("pg_notify" in sql for tx in engine.transactions for sql in tx.statements)

    def test_publish_clears_evicted_at_and_resets_the_attempts(self) -> None:
        sql = re.sub(r"\s+", " ", str(artwork_fetch_store._PUBLISH_SQL))

        assert "evicted_at = NULL" in sql
        assert "fetch_attempts = 0" in sql
        assert "merged_into_id IS NULL" in sql

    def test_every_sql_that_writes_skips_merged_rows(self) -> None:
        for name in ("_DEFER_SQL", "_RECORD_FAILURE_SQL", "_MARK_PERMANENT_SQL", "_PUBLISH_SQL"):
            sql = str(getattr(artwork_fetch_store, name))
            assert "merged_into_id IS NULL" in sql, name


class TestWakeHook:
    async def test_the_writer_wakes_step_two_after_saving_a_batch(self) -> None:
        saved: list[dict[uuid.UUID, str]] = []
        woken: list[bool] = []

        class _Store:
            async def write_blurhashes(self, batch: dict[uuid.UUID, str]) -> list[uuid.UUID]:
                saved.append(batch)
                return list(batch)

        writer = BlurhashBatchWriter(
            _Store(),  # type: ignore[arg-type]
            on_flushed=lambda: woken.append(True),
        )
        writer.submit(uuid.uuid4(), "L6PZfSi_.AyE_3t7t7R**0o#DgR4")
        await writer.flush()
        await writer.flush()  # vacío: no despierta

        assert len(saved) == 1
        assert woken == [True]
