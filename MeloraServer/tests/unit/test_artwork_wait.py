"""Espera acotada a las miniaturas (m27-artwork §1.9, S10, [DA-2]), con dobles."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.media.artwork_ingest import ArtworkThumbnailIngest, BlurhashBatchWriter
from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_refs import ArtworkRef, ArtworkSigner, TrackArtworkRefs
from melora.media.artwork_store import ThumbnailSource
from melora.media.artwork_wait import ArtworkWait
from melora.media.image_fetch import FetchedImage
from melora.media.image_host_limiter import ImageHostLimiter

HOST = "lh3.googleusercontent.com"


def _ref(blurhash: str | None = None, state: str = "pending") -> ArtworkRef:
    return ArtworkRef(uuid.uuid4(), state, blurhash, "none")  # type: ignore[arg-type]


def _virtual_id(index: int) -> uuid.UUID:
    """Un id virtual, construido como lo hace produccion: el nibble de version a 8 en los BYTES.

    `uuid.UUID(int=..., version=8)` solo se acepta desde Python 3.14, y produccion corre 3.12
    (`python:3.12-slim`), donde lanza `ValueError: illegal version number`. `artwork_virtual.py` nunca
    uso ese atajo -- fija el nibble sobre los bytes del HMAC y llama a `UUID(bytes=...)`, que no valida
    la version--, asi que el defecto era solo de esta prueba: usaba una forma que el servidor no tiene.
    """
    raw = bytearray(uuid.UUID(int=index).bytes)
    raw[6] = (raw[6] & 0x0F) | 0x80
    raw[8] = (raw[8] & 0x3F) | 0x80
    return uuid.UUID(bytes=bytes(raw))


def _source(ref: ArtworkRef) -> ThumbnailSource:
    return ThumbnailSource(f"cover:https://{HOST}/{ref.artwork_id}", ArtworkKind.COVER)


class _FakeSources:
    """Cuenta las conexiones abiertas: durante la espera tiene que haber 0 (R-M1)."""

    def __init__(self, refs: Sequence[ArtworkRef]) -> None:
        self._by_id = {ref.artwork_id: _source(ref) for ref in refs}
        self.open_connections = 0
        self.lookups: list[list[uuid.UUID]] = []

    async def thumbnail_sources(self, artwork_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, ThumbnailSource]:
        self.open_connections += 1
        try:
            await asyncio.sleep(0)
            self.lookups.append(list(artwork_ids))
            return {i: self._by_id[i] for i in artwork_ids if i in self._by_id}
        finally:
            self.open_connections -= 1


class _FakeIngest:
    def __init__(self, sources: _FakeSources | None = None) -> None:
        self.futures: dict[uuid.UUID, asyncio.Future[str | None]] = {}
        self.sessions: list[str] = []
        self.failed: set[uuid.UUID] = set()
        self.connections_open_at_request: list[int] = []
        self._sources = sources

    def request_thumbnail(
        self, *, session_id: str, artwork_id: uuid.UUID, source_url_canonical: str, kind: ArtworkKind
    ) -> asyncio.Future[str | None]:
        if self._sources is not None:
            self.connections_open_at_request.append(self._sources.open_connections)
        self.sessions.append(session_id)
        future = asyncio.get_running_loop().create_future()
        self.futures[artwork_id] = future
        return future

    def has_failed_recently(self, artwork_id: uuid.UUID) -> bool:
        return artwork_id in self.failed


def _wait(
    refs: Sequence[ArtworkRef],
    ingest: _FakeIngest | None = None,
    limiter: ImageHostLimiter | None = None,
    sources: _FakeSources | None = None,
    **options: float,
) -> tuple[ArtworkWait, _FakeIngest, _FakeSources]:
    sources = sources or _FakeSources(refs)
    ingest = ingest or _FakeIngest(sources)
    waiter = ArtworkWait(
        sources=sources, ingest=ingest, limiter=limiter or ImageHostLimiter(), **options  # type: ignore[arg-type]
    )
    return waiter, ingest, sources


class TestBudget:
    async def test_blurhash_arriving_within_the_budget_is_returned(self) -> None:
        ref = _ref()
        waiter, ingest, _ = _wait([ref])
        task = asyncio.create_task(waiter.blurhashes_within_budget("s", [ref]))
        await asyncio.sleep(0.01)
        ingest.futures[ref.artwork_id].set_result("LEHV6n")

        assert await task == {ref.artwork_id: "LEHV6n"}

    async def test_late_blurhash_is_not_returned_and_its_future_is_not_cancelled(self) -> None:
        on_time, late = _ref(), _ref()
        waiter, ingest, _ = _wait([on_time, late], budget_seconds=0.1)
        task = asyncio.create_task(waiter.blurhashes_within_budget("s", [on_time, late]))
        await asyncio.sleep(0.01)
        ingest.futures[on_time.artwork_id].set_result("A")

        started = time.monotonic()
        result = await task

        assert result == {on_time.artwork_id: "A"}
        assert time.monotonic() - started < 0.4
        late_future = ingest.futures[late.artwork_id]
        assert not late_future.done()
        assert not late_future.cancelled()
        late_future.set_result("B")  # el trabajo sigue vivo y puede terminar después

    async def test_budget_is_for_the_whole_response_not_per_row(self) -> None:
        refs = [_ref() for _ in range(8)]
        waiter, _, _ = _wait(refs, budget_seconds=0.15)

        started = time.monotonic()
        assert await waiter.blurhashes_within_budget("s", refs) == {}

        assert time.monotonic() - started < 0.4


class TestWhoWaits:
    async def test_no_slot_means_no_wait_for_that_row(self) -> None:
        ref = _ref()
        limiter = ImageHostLimiter()
        limiter.report_throttled(HOST)  # host frenado: no hay hueco inmediato
        waiter, ingest, _ = _wait([ref], limiter=limiter, budget_seconds=5.0)

        started = time.monotonic()
        assert await waiter.blurhashes_within_budget("s", [ref]) == {}

        assert time.monotonic() - started < 0.5
        assert ref.artwork_id in ingest.futures  # sigue en la cola, sin que nadie la espere
        assert not ingest.futures[ref.artwork_id].cancelled()

    async def test_only_pending_rows_without_blurhash_are_candidates(self) -> None:
        pending = _ref()
        refs = [pending, _ref("hash"), _ref(state="available"), _ref(state="unavailable"), None]
        failed = _ref()
        refs.append(failed)
        waiter, ingest, sources = _wait([r for r in refs if r is not None])
        ingest.failed.add(failed.artwork_id)

        await waiter.blurhashes_within_budget("s", refs)

        assert sources.lookups == [[pending.artwork_id]]
        assert list(ingest.futures) == [pending.artwork_id]

    async def test_virtual_ids_do_not_take_the_slots_of_real_pending_rows(self) -> None:
        virtual_refs = [
            ArtworkRef(_virtual_id(index), "pending", None, "none") for index in range(24)
        ]
        real = _ref()
        refs = [*virtual_refs, real]
        waiter, ingest, sources = _wait(refs, budget_seconds=0.05)

        await waiter.blurhashes_within_budget("s", refs)

        assert sources.lookups == [[real.artwork_id]]
        assert list(ingest.futures) == [real.artwork_id]

    async def test_repeated_artwork_is_requested_once(self) -> None:
        ref = _ref()
        waiter, ingest, sources = _wait([ref], budget_seconds=0.05)

        await waiter.blurhashes_within_budget("s", [ref, ref, ref])

        assert sources.lookups == [[ref.artwork_id]]
        assert len(ingest.futures) == 1


class TestCaps:
    async def test_only_the_first_24_rows_are_requested(self) -> None:
        refs = [_ref() for _ in range(30)]
        waiter, ingest, _ = _wait(refs, budget_seconds=0.05)

        await waiter.blurhashes_within_budget("s", refs)

        assert list(ingest.futures) == [ref.artwork_id for ref in refs[:24]]

    async def test_at_most_8_are_awaited_in_parallel(self) -> None:
        refs = [_ref() for _ in range(20)]
        waiter, ingest, _ = _wait(refs, budget_seconds=0.2)
        task = asyncio.create_task(waiter.blurhashes_within_budget("s", refs))
        await asyncio.sleep(0.05)

        assert len(ingest.futures) == 8

        await task
        # Pasado el presupuesto, el resto se encola sin esperarlo (hasta el tope de 24 filas).
        assert len(ingest.futures) == 20

    async def test_rows_waiting_behind_the_first_8_are_requested_as_slots_free_up(self) -> None:
        refs = [_ref() for _ in range(10)]
        waiter, ingest, _ = _wait(refs, budget_seconds=1.0)
        task = asyncio.create_task(waiter.blurhashes_within_budget("s", refs))
        await asyncio.sleep(0.02)
        ingest.futures[refs[0].artwork_id].set_result("A")
        await asyncio.sleep(0.02)

        assert len(ingest.futures) == 9

        for ref in refs[1:]:
            if ref.artwork_id in ingest.futures:
                ingest.futures[ref.artwork_id].set_result("X")
        for ref in refs[9:]:
            await asyncio.sleep(0.01)
            ingest.futures[ref.artwork_id].set_result("X")
        assert len(await task) == 10

    async def test_per_session_cap_is_enforced_by_the_real_ingest(self) -> None:
        refs = [_ref() for _ in range(6)]
        release = asyncio.Event()
        fetched: list[str] = []

        class _BlockedFetcher:
            async def fetch(self, url: str, *, kind: str) -> FetchedImage:
                fetched.append(url)
                await release.wait()
                raise AssertionError("no debería llegar")

        ingest = ArtworkThumbnailIngest(
            fetcher=_BlockedFetcher(),  # type: ignore[arg-type]
            limiter=ImageHostLimiter(),
            image_cpu=AsyncMock(),
            writer=BlurhashBatchWriter(AsyncMock()),
            max_per_session=2,
        )
        sources = _FakeSources(refs)
        waiter = ArtworkWait(sources=sources, ingest=ingest, limiter=ImageHostLimiter(), budget_seconds=0.1)
        try:
            assert await waiter.blurhashes_within_budget("session-a", refs) == {}
            await asyncio.sleep(0.02)
            assert len(fetched) == 2  # las otras 4 no se encolaron
            # Otra sesión no comparte el tope.
            other = _ref()
            other_waiter = ArtworkWait(
                sources=_FakeSources([other]), ingest=ingest, limiter=ImageHostLimiter(), budget_seconds=0.05
            )
            await other_waiter.blurhashes_within_budget("session-b", [other])
            await asyncio.sleep(0.02)
            assert len(fetched) == 3
        finally:
            await ingest.aclose()


class TestNoConnectionHeld:
    async def test_sources_connection_is_back_before_anything_is_requested_or_awaited(self) -> None:
        refs = [_ref() for _ in range(3)]
        sources = _FakeSources(refs)
        waiter, ingest, _ = _wait(refs, sources=sources, budget_seconds=0.05)
        observed: list[int] = []
        original = asyncio.wait

        async def spying_wait(*args: object, **kwargs: object):  # type: ignore[no-untyped-def]
            observed.append(sources.open_connections)
            return await original(*args, **kwargs)  # type: ignore[arg-type]

        asyncio.wait = spying_wait  # type: ignore[assignment]
        try:
            await waiter.blurhashes_within_budget("s", refs)
        finally:
            asyncio.wait = original  # type: ignore[assignment]

        assert observed and set(observed) == {0}
        assert set(ingest.connections_open_at_request) == {0}

    async def test_session_id_reaches_the_ingest(self) -> None:
        ref = _ref()
        waiter, ingest, _ = _wait([ref], budget_seconds=0.02)

        await waiter.blurhashes_within_budget("session-xyz", [ref])

        assert ingest.sessions == ["session-xyz"]


class _FakeRefs:
    def __init__(self, tracks: dict[uuid.UUID, TrackArtworkRefs], by_id: dict[uuid.UUID, ArtworkRef]) -> None:
        self._tracks = tracks
        self._by_id = by_id

    async def resolve_for_tracks(self, track_ids: Sequence[uuid.UUID], *, pinned_album_id: object = None):  # type: ignore[no-untyped-def]
        return self._tracks

    async def resolve_for_artwork_ids(self, ids: Sequence[uuid.UUID]):  # type: ignore[no-untyped-def]
        return self._by_id


class _Session:
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()


class TestServingIntegration:
    def _serving(self, refs: _FakeRefs, all_refs: list[ArtworkRef]) -> tuple[ArtworkServing, _FakeIngest]:
        sources = _FakeSources(all_refs)
        ingest = _FakeIngest(sources)
        waiter = ArtworkWait(
            sources=sources, ingest=ingest, limiter=ImageHostLimiter(), budget_seconds=0.1  # type: ignore[arg-type]
        )
        serving = ArtworkServing(refs, lambda: object(), clock=lambda: datetime.now(timezone.utc), wait=waiter)  # type: ignore[arg-type]
        return serving, ingest

    async def test_load_serves_the_arrived_blurhash_and_leaves_late_ones_null(self) -> None:
        on_time, late = _ref(), _ref()
        track_id = uuid.uuid4()
        refs = _FakeRefs({track_id: TrackArtworkRefs(track=on_time, album=late)}, {})
        serving, ingest = self._serving(refs, [on_time, late])
        loading = asyncio.create_task(serving.load(_Session(), track_ids=[track_id]))  # type: ignore[arg-type]
        await asyncio.sleep(0.01)
        ingest.futures[on_time.artwork_id].set_result("LEHV6n")

        artwork = await loading

        assert artwork.tracks[track_id].track.blurhash == "LEHV6n"  # type: ignore[union-attr]
        assert artwork.tracks[track_id].track.state == "pending"  # type: ignore[union-attr]
        assert artwork.tracks[track_id].album.blurhash is None  # type: ignore[union-attr]
        assert not ingest.futures[late.artwork_id].cancelled()

    async def test_payloads_that_do_not_wait_never_touch_the_ingest(self) -> None:
        ref = _ref()
        requested = uuid.uuid4()
        refs = _FakeRefs({}, {requested: ref})
        serving, ingest = self._serving(refs, [ref])

        artwork = await serving.load(
            _Session(), artwork_ids=[requested], wait_for_thumbnails=False  # type: ignore[arg-type]
        )

        assert ingest.futures == {}
        assert artwork.by_id[requested].blurhash is None

    async def test_without_a_waiter_nothing_waits(self) -> None:
        ref = _ref()
        requested = uuid.uuid4()
        serving = ArtworkServing(_FakeRefs({}, {requested: ref}), lambda: object())  # type: ignore[arg-type]

        artwork = await serving.load(_Session(), artwork_ids=[requested])  # type: ignore[arg-type]

        assert artwork.by_id[requested] is ref
