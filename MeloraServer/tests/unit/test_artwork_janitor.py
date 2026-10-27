"""Limpieza y promoción de carátulas (m27-artwork §1.11, S12), sin base real.

La base es un doble: se comprueba el **texto** de las sentencias (qué tablas cuentan como
referencia, que el alias se resuelve, que el desalojo vuelve a comprobar en la propia
sentencia) y la **orquestación** (el fichero se borra después del `COMMIT`, el presupuesto
desaloja temporales y avisa de las persistentes). Que PostgreSQL evalúe bien las sentencias
es de la prueba de integración T4.
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from pathlib import Path
from typing import Any

import pytest

from melora.media import artwork_janitor
from melora.media.artwork_fetch_store import StorageUsage
from melora.media.artwork_files import derivative_path, original_path
from melora.media.artwork_ingest import ArtworkFetcher, ArtworkStorageLimits
from melora.media.artwork_janitor import (
    ARTWORK_TTL_SECONDS,
    ArtworkJanitor,
    ArtworkJanitorStore,
    LRU_BATCH_SIZE,
    EvictedArtwork,
)
from melora.media.artwork_profiles import ARTWORK_PROFILE_NAMES

GIB = 1024**3
LIMITS = ArtworkStorageLimits(storage_budget_bytes=10 * GIB, min_free_bytes=GIB)


def _sql(statement: Any) -> str:
    return re.sub(r"\s+", " ", str(statement))


def _content_hash(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


class TestReferenceQuery:
    @pytest.mark.parametrize(
        "fragment",
        [
            "FROM track_like",
            "FROM playlist_item",
            "FROM listen",
            "FROM track_asset",
            "JOIN saved_album sa",
            "JOIN followed_artist fa",
            "FROM followed_external_artist",
            "FROM saved_external_album",
        ],
    )
    def test_every_table_counts_as_a_reference(self, fragment: str) -> None:
        assert fragment in _sql(artwork_janitor._RESOLVED_REFERENCES)

    def test_a_like_on_a_track_reaches_its_album_and_its_artists(self) -> None:
        # La herencia (D-246.1): pista, álbumes por `album_track`, artista de la pista y
        # artista principal de cada álbum, todos desde la misma lista de pistas referenciadas.
        sql = _sql(artwork_janitor._RAW_REFERENCES)
        assert "SELECT t.artwork_id AS artwork_id FROM track t" in sql
        assert "JOIN album_track at ON at.album_id = al.id" in sql
        assert "JOIN track t ON t.primary_artist_id = art.id" in sql
        assert "JOIN album al ON al.primary_artist_id = alart.id" in sql
        assert "SELECT track_id FROM track_like" in sql

    def test_the_alias_is_resolved_on_the_referenced_side(self) -> None:
        # R-H1: una referencia a `X` cuenta para COALESCE(X.merged_into_id, X.id).
        sql = _sql(artwork_janitor._RESOLVED_REFERENCES)
        assert "COALESCE(x.merged_into_id, x.id)" in sql
        assert "r.artwork_id = x.id" in sql

    def test_promotion_and_eviction_share_the_same_query(self) -> None:
        resolved = _sql(artwork_janitor._RESOLVED_REFERENCES)
        assert resolved in _sql(artwork_janitor._PROMOTE_SQL)
        assert resolved in _sql(artwork_janitor._EVICT_EXPIRED_SQL)
        assert resolved in _sql(artwork_janitor._EVICT_LRU_SQL)

    def test_promotion_only_goes_one_way_and_only_over_survivors(self) -> None:
        sql = _sql(artwork_janitor._PROMOTE_SQL)
        assert "SET persistence = 'persistent'" in sql
        assert "a.persistence = 'temporary_ttl'" in sql
        assert "a.merged_into_id IS NULL" in sql


class TestEvictionStatement:
    @pytest.mark.parametrize("statement", ["_EVICT_EXPIRED_SQL", "_EVICT_LRU_SQL"])
    def test_the_reference_is_rechecked_inside_the_update_itself(self, statement: str) -> None:
        sql = _sql(getattr(artwork_janitor, statement))
        update_part = sql[sql.index("UPDATE artwork SET") :]
        assert "NOT EXISTS (SELECT 1 FROM (SELECT COALESCE(x.merged_into_id" in update_part
        assert "ref.id = artwork.id" in update_part

    @pytest.mark.parametrize("statement", ["_EVICT_EXPIRED_SQL", "_EVICT_LRU_SQL"])
    def test_an_evicted_row_goes_back_to_pending_and_is_never_deleted(self, statement: str) -> None:
        sql = _sql(getattr(artwork_janitor, statement))
        assert "SET state = 'pending', content_hash = NULL, evicted_at = now(), fetch_attempts = 0" in sql
        assert "DELETE" not in sql.upper()
        # Ni el BlurHash ni las fuentes se tocan (D-246.2).
        assert "blurhash" not in sql
        assert "artwork_source" not in sql

    @pytest.mark.parametrize("statement", ["_EVICT_EXPIRED_SQL", "_EVICT_LRU_SQL"])
    def test_only_temporary_unmerged_rows_with_bytes_are_candidates(self, statement: str) -> None:
        sql = _sql(getattr(artwork_janitor, statement))
        assert "a.persistence = 'temporary_ttl'" in sql
        assert "a.merged_into_id IS NULL" in sql
        assert "a.content_hash IS NOT NULL" in sql
        assert "FOR UPDATE OF a SKIP LOCKED" in sql
        assert "persistence = 'persistent'" not in sql

    def test_expiry_counts_from_last_access_and_lru_does_not_need_it(self) -> None:
        expired = _sql(artwork_janitor._EVICT_EXPIRED_SQL)
        lru = _sql(artwork_janitor._EVICT_LRU_SQL)
        assert "a.last_accessed_at + make_interval(secs => :ttl_seconds) < now()" in expired
        assert ":ttl_seconds" not in lru
        assert "ORDER BY a.last_accessed_at ASC" in lru

    def test_the_ttl_is_seven_days(self) -> None:
        assert ARTWORK_TTL_SECONDS == 7 * 24 * 3600


class _Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Any, ...]]:
        return self._rows

    def first(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None


class _Transaction:
    def __init__(self, engine: _Engine, *, commits: bool = True) -> None:
        self._engine = engine
        self._commits = commits

    async def __aenter__(self) -> _Transaction:
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        if self._commits:
            self._engine.on_commit()
            self._engine.events.append("commit")
        return False

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        self._engine.statements.append(_sql(statement))
        self._engine.params.append(params or {})
        return _Result(self._engine.rows if self._commits else [])


class _Engine:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self.rows = rows or []
        self.events: list[str] = []
        self.statements: list[str] = []
        self.params: list[dict[str, Any]] = []
        self.on_commit = lambda: None

    def begin(self) -> _Transaction:
        return _Transaction(self)

    def connect(self) -> _Transaction:
        return _Transaction(self, commits=False)


class _FakeStore:
    """Un doble de `ArtworkJanitorStore` con un estado mínimo."""

    def __init__(self) -> None:
        self.expired_batches: list[tuple[EvictedArtwork, ...]] = []
        self.lru_batches: list[tuple[EvictedArtwork, ...]] = []
        self.lru_calls: list[int] = []
        self.hashes_in_use: set[str] = set()
        self.promotions = 0

    async def promote_referenced(self, limit: int = 500) -> int:
        self.promotions += 1
        return 0

    async def evict_expired(self, ttl_seconds: int = 0, limit: int = 500) -> tuple[EvictedArtwork, ...]:
        return self.expired_batches.pop(0) if self.expired_batches else ()

    async def evict_lru(self, limit: int = 50) -> tuple[EvictedArtwork, ...]:
        self.lru_calls.append(limit)
        return self.lru_batches.pop(0) if self.lru_batches else ()

    async def is_hash_in_use(self, content_hash: str) -> bool:
        return content_hash in self.hashes_in_use


def _make_files(root: Path, content_hash: str) -> list[Path]:
    paths = [original_path(root, content_hash, "jpg")]
    paths += [derivative_path(root, content_hash, profile) for profile in ARTWORK_PROFILE_NAMES]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    return paths


def _janitor(
    tmp_path: Path,
    store: Any,
    usages: list[StorageUsage] | None = None,
    *,
    free: int = 100 * GIB,
    limits: ArtworkStorageLimits = LIMITS,
) -> ArtworkJanitor:
    queue = list(usages or [StorageUsage(0, 0)])

    async def storage_usage() -> StorageUsage:
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return ArtworkJanitor(
        store=store,
        storage_usage=storage_usage,
        artwork_root=tmp_path / "artwork",
        limits=limits,
        free_bytes=lambda _path: free,
    )


class TestEvictionStore:
    async def test_an_expired_row_is_returned_with_its_old_hash_and_nothing_is_deleted(self) -> None:
        artwork_id = uuid.uuid4()
        engine = _Engine([(artwork_id, _content_hash("a"))])

        evicted = await ArtworkJanitorStore(engine).evict_expired(60, 10)  # type: ignore[arg-type]

        assert evicted == (EvictedArtwork(artwork_id, _content_hash("a")),)
        assert engine.params == [{"ttl_seconds": 60, "limit": 10}]
        assert not any("DELETE" in statement.upper() for statement in engine.statements)

    async def test_the_files_are_deleted_only_after_the_commit(self, tmp_path: Path) -> None:
        content_hash = _content_hash("a")
        root = (tmp_path / "artwork")
        paths = _make_files(root, content_hash)
        engine = _Engine([(uuid.uuid4(), content_hash)])
        seen_at_commit: list[bool] = []
        engine.on_commit = lambda: seen_at_commit.append(all(path.exists() for path in paths))
        janitor = _janitor(tmp_path, ArtworkJanitorStore(engine))  # type: ignore[arg-type]

        await janitor.make_room()

        assert seen_at_commit == [True]
        assert not any(path.exists() for path in paths)

    async def test_a_failed_transaction_deletes_no_file(self, tmp_path: Path) -> None:
        from sqlalchemy.exc import OperationalError

        content_hash = _content_hash("a")
        paths = _make_files((tmp_path / "artwork"), content_hash)

        class _Failing(_Engine):
            def begin(self) -> Any:
                raise OperationalError("x", {}, Exception("boom"))

        janitor = _janitor(tmp_path, ArtworkJanitorStore(_Failing()))  # type: ignore[arg-type]

        with pytest.raises(artwork_janitor.DatabaseUnavailableError):
            await janitor.make_room()

        assert all(path.exists() for path in paths)


class TestFiles:
    async def test_an_unreferenced_row_loses_its_original_and_its_derivatives(
        self, tmp_path: Path
    ) -> None:
        content_hash = _content_hash("a")
        paths = _make_files((tmp_path / "artwork"), content_hash)
        store = _FakeStore()
        store.expired_batches.append((EvictedArtwork(uuid.uuid4(), content_hash),))

        await _janitor(tmp_path, store).run_once()

        assert not any(path.exists() for path in paths)

    async def test_a_row_the_statement_did_not_return_keeps_its_files(self, tmp_path: Path) -> None:
        # Referenciada (o persistente): la sentencia no la devuelve y su original sigue.
        kept = _make_files((tmp_path / "artwork"), _content_hash("persistent"))
        store = _FakeStore()

        await _janitor(tmp_path, store).run_once()

        assert all(path.exists() for path in kept)

    async def test_a_hash_that_another_row_published_meanwhile_is_not_deleted(
        self, tmp_path: Path
    ) -> None:
        content_hash = _content_hash("a")
        paths = _make_files((tmp_path / "artwork"), content_hash)
        store = _FakeStore()
        store.hashes_in_use.add(content_hash)
        store.expired_batches.append((EvictedArtwork(uuid.uuid4(), content_hash),))

        await _janitor(tmp_path, store).run_once()

        assert all(path.exists() for path in paths)

    async def test_a_missing_file_is_not_an_error(self, tmp_path: Path) -> None:
        store = _FakeStore()
        store.expired_batches.append((EvictedArtwork(uuid.uuid4(), _content_hash("gone")),))

        await _janitor(tmp_path, store).run_once()


class TestBudget:
    async def test_over_budget_evicts_temporaries_batch_by_batch_until_it_fits(
        self, tmp_path: Path
    ) -> None:
        store = _FakeStore()
        store.lru_batches = [(EvictedArtwork(uuid.uuid4(), _content_hash("a")),)] * 2
        over = StorageUsage(total_bytes=6 * GIB, persistent_bytes=0)
        fits = StorageUsage(total_bytes=GIB, persistent_bytes=0)

        await _janitor(tmp_path, store, [over, over, fits]).run_once()

        assert store.lru_calls == [artwork_janitor.LRU_BATCH_SIZE, artwork_janitor.LRU_BATCH_SIZE]

    async def test_within_budget_nothing_is_evicted_by_lru(self, tmp_path: Path) -> None:
        store = _FakeStore()

        await _janitor(tmp_path, store, [StorageUsage(GIB, 0)]).run_once()

        assert store.lru_calls == []

    async def test_lru_never_selects_a_persistent_row(self) -> None:
        assert "a.persistence = 'temporary_ttl'" in _sql(artwork_janitor._EVICT_LRU_SQL)

    async def test_persistent_over_budget_alerts_and_stops_when_nothing_is_evictable(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = _FakeStore()
        over = StorageUsage(total_bytes=6 * GIB, persistent_bytes=6 * GIB)

        with caplog.at_level(logging.WARNING):
            await _janitor(tmp_path, store, [over]).run_once()

        assert store.lru_calls == [artwork_janitor.LRU_BATCH_SIZE]
        messages = " ".join(record.getMessage() for record in caplog.records)
        assert "persistentes pasan del 80" in messages
        assert "no queda nada temporal que desalojar" in messages

    async def test_below_the_free_space_minimum_alerts(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = _FakeStore()

        with caplog.at_level(logging.WARNING):
            await _janitor(tmp_path, store, free=GIB // 2).run_once()

        assert store.lru_calls == [artwork_janitor.LRU_BATCH_SIZE]
        assert "espacio libre mínimo" in " ".join(r.getMessage() for r in caplog.records)

    async def test_the_pass_order_is_promotion_then_eviction_then_budget(
        self, tmp_path: Path
    ) -> None:
        calls: list[str] = []
        store = _FakeStore()

        async def promote(limit: int = 500) -> int:
            calls.append("promote")
            return 0

        async def expired(ttl_seconds: int = 0, limit: int = 500) -> tuple[EvictedArtwork, ...]:
            calls.append("expired")
            return ()

        async def lru(limit: int = 50) -> tuple[EvictedArtwork, ...]:
            calls.append("lru")
            return ()

        store.promote_referenced = promote  # type: ignore[method-assign]
        store.evict_expired = expired  # type: ignore[method-assign]
        store.evict_lru = lru  # type: ignore[method-assign]

        await _janitor(tmp_path, store, free=0).run_once()

        assert calls == ["promote", "expired", "lru"]


class _UsageStore:
    def __init__(self, usages: list[StorageUsage]) -> None:
        self._usages = usages

    async def storage_usage(self) -> StorageUsage:
        return self._usages.pop(0) if len(self._usages) > 1 else self._usages[0]


class TestMakeRoomFromStepTwo:
    def _fetcher(self, tmp_path: Path, usages: list[StorageUsage], make_room: Any) -> ArtworkFetcher:
        return ArtworkFetcher(
            store=_UsageStore(usages),  # type: ignore[arg-type]
            fetcher=None,  # type: ignore[arg-type]
            limiter=None,  # type: ignore[arg-type]
            image_cpu=None,  # type: ignore[arg-type]
            artwork_root=tmp_path / "artwork",
            limits=LIMITS,
            free_bytes=lambda _path: 100 * GIB,
            make_room=make_room,
        )

    async def test_it_evicts_a_batch_and_publishes_if_that_made_room(self, tmp_path: Path) -> None:
        calls: list[int] = []

        async def make_room() -> int:
            calls.append(1)
            return 5

        full = StorageUsage(total_bytes=5 * GIB, persistent_bytes=0)
        fetcher = self._fetcher(tmp_path, [full, StorageUsage(GIB, 0)], make_room)

        assert await fetcher._refuses_for_budget(100) is False
        assert calls == [1]

    async def test_it_refuses_if_nothing_was_evictable(self, tmp_path: Path) -> None:
        async def make_room() -> int:
            return 0

        full = StorageUsage(total_bytes=5 * GIB, persistent_bytes=0)

        assert await self._fetcher(tmp_path, [full], make_room)._refuses_for_budget(100) is True

    async def test_it_tries_once_only(self, tmp_path: Path) -> None:
        calls: list[int] = []

        async def make_room() -> int:
            calls.append(1)
            return 5

        full = StorageUsage(total_bytes=5 * GIB, persistent_bytes=0)

        assert await self._fetcher(tmp_path, [full], make_room)._refuses_for_budget(100) is True
        assert calls == [1]

    async def test_it_does_not_evict_when_it_fits(self, tmp_path: Path) -> None:
        async def make_room() -> int:
            raise AssertionError("no debía desalojar")

        fetcher = self._fetcher(tmp_path, [StorageUsage(GIB, 0)], make_room)

        assert await fetcher._refuses_for_budget(100) is False


class TestMakeRoomMutualExclusion:
    async def test_concurrent_callers_over_budget_produce_one_eviction_pass(
        self, tmp_path: Path
    ) -> None:
        import asyncio

        store = _FakeStore()
        store.lru_batches.append((EvictedArtwork(uuid.uuid4(), _content_hash("a")),))
        real_evict = store.evict_lru

        async def slow_evict(limit: int = 50) -> tuple[EvictedArtwork, ...]:
            await asyncio.sleep(0.01)  # deja que los demás lleguen al cerrojo
            return await real_evict(limit)

        store.evict_lru = slow_evict  # type: ignore[method-assign]

        async def usage_after_eviction() -> StorageUsage:
            over = 100 * GIB if not store.lru_calls else 0
            return StorageUsage(over, 0)

        janitor = ArtworkJanitor(
            store=store,  # type: ignore[arg-type]
            storage_usage=usage_after_eviction,
            artwork_root=tmp_path / "artwork",
            limits=LIMITS,
            free_bytes=lambda _path: 100 * GIB,
        )

        results = await asyncio.gather(*(janitor.make_room() for _ in range(5)))

        assert store.lru_calls == [LRU_BATCH_SIZE]
        assert results == [1] * 5
