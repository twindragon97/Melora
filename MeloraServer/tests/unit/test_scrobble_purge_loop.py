"""Bucle de la purga del outbox (M22 S7): comparte `stop_event` y una excepción no lo tumba."""

from __future__ import annotations

import asyncio

from melora.worker.scrobble_purge import run_scrobble_purge_loop


async def test_loop_survives_an_exception_and_stops_with_the_event():
    stop_event = asyncio.Event()
    calls = 0

    async def run_pass() -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        if calls == 3:
            stop_event.set()
        return False

    await asyncio.wait_for(
        run_scrobble_purge_loop(stop_event, run_pass=run_pass, interval_seconds=0.01), timeout=5
    )

    assert calls == 3


async def test_loop_does_not_run_when_already_stopped():
    stop_event = asyncio.Event()
    stop_event.set()
    calls = 0

    async def run_pass() -> bool:
        nonlocal calls
        calls += 1
        return False

    await run_scrobble_purge_loop(stop_event, run_pass=run_pass, interval_seconds=0.01)

    assert calls == 0
