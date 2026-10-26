"""M27 F3 (R-M2): el bucle del escritor de BlurHash sobrevive a cualquier fallo de un lote."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any
from unittest.mock import AsyncMock

from melora.media.artwork_ingest import BlurhashBatchWriter

FLUSH_SECONDS = 0.01
WAIT_SECONDS = 2.0


async def _until(condition: Any) -> None:
    async with asyncio.timeout(WAIT_SECONDS):
        while not condition():
            await asyncio.sleep(0.005)


class TestWriterLoopSurvives:
    async def test_an_oserror_in_a_flush_leaves_the_writer_alive(self) -> None:
        store = AsyncMock()
        store.write_blurhashes.side_effect = [OSError("disco"), None]
        writer = BlurhashBatchWriter(store, flush_seconds=FLUSH_SECONDS)
        writer.start()
        try:
            writer.submit(uuid.uuid4(), "A")
            await _until(lambda: store.write_blurhashes.await_count >= 1)
            second = uuid.uuid4()
            writer.submit(second, "B")
            await _until(lambda: store.write_blurhashes.await_count >= 2)
            assert store.write_blurhashes.await_args.args[0] == {second: "B"}
            assert writer._task is not None and not writer._task.done()
        finally:
            await writer.aclose()

    async def test_an_on_flushed_exception_does_not_stop_the_loop(self) -> None:
        store = AsyncMock()
        calls: list[int] = []

        def on_flushed() -> None:
            calls.append(1)
            raise RuntimeError("callback")

        writer = BlurhashBatchWriter(store, flush_seconds=FLUSH_SECONDS, on_flushed=on_flushed)
        writer.start()
        try:
            writer.submit(uuid.uuid4(), "A")
            await _until(lambda: len(calls) >= 1)
            writer.submit(uuid.uuid4(), "B")
            await _until(lambda: len(calls) >= 2)
            assert writer._task is not None and not writer._task.done()
        finally:
            await writer.aclose()

    async def test_the_failure_log_carries_the_type_and_no_payload(
        self, caplog: Any
    ) -> None:
        store = AsyncMock()
        store.write_blurhashes.side_effect = [OSError("secreto-del-lote"), None]
        writer = BlurhashBatchWriter(store, flush_seconds=FLUSH_SECONDS)
        writer.start()
        try:
            writer.submit(uuid.uuid4(), "HASH-PRIVADO")
            await _until(lambda: store.write_blurhashes.await_count >= 1)
            await asyncio.sleep(0.02)
        finally:
            await writer.aclose()

        assert "OSError" in caplog.text
        assert "secreto-del-lote" not in caplog.text
        assert "HASH-PRIVADO" not in caplog.text


class TestWriterBounds:
    def test_pending_never_exceeds_the_cap_and_drops_the_oldest(self) -> None:
        writer = BlurhashBatchWriter(AsyncMock(), max_pending=5)
        ids = [uuid.uuid4() for _ in range(20)]

        for index, artwork_id in enumerate(ids):
            writer.submit(artwork_id, f"h{index}")
            assert len(writer._pending) <= 5

        assert list(writer._pending) == ids[-5:]

    async def test_cancellation_still_stops_the_loop_cleanly(self) -> None:
        writer = BlurhashBatchWriter(AsyncMock(), flush_seconds=FLUSH_SECONDS)
        writer.start()
        task = writer._task
        assert task is not None
        await asyncio.sleep(0.02)

        task.cancel()
        await asyncio.wait({task}, timeout=WAIT_SECONDS)

        assert task.cancelled()
