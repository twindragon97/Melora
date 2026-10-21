"""Arranque, parada y sondeo de la cola del listener en el lifespan (M19 S6b)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from fastapi import FastAPI

from melora.interfaces.http.app import _close_services_on_shutdown
from melora.realtime.lifecycle import (
    RealtimeRuntime,
    run_queue_usage_monitor,
    start_realtime,
    stop_realtime,
)
from melora.realtime.progress_cache import ProgressCache


class _FakeListener:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.closed = False

    async def run(self) -> None:
        self.started.set()
        try:
            await asyncio.Event().wait()
        finally:
            # Lo que hace `RealtimeListener.run` al cancelarse: cerrar la conexión.
            await asyncio.sleep(0)
            self.closed = True


def _runtime(listener: Any, *, enabled: bool = True, usage: Any = None) -> RealtimeRuntime:
    async def read_queue_usage() -> float:
        return 0.0

    return RealtimeRuntime(
        enabled=enabled,
        progress_cache=ProgressCache(),
        listener=listener,
        read_queue_usage=usage or read_queue_usage,
    )


def _app_with(runtime: RealtimeRuntime) -> FastAPI:
    app = FastAPI()
    app.state.realtime = runtime
    return app


async def test_desactivado_no_arranca_ninguna_tarea() -> None:
    listener = _FakeListener()
    app = _app_with(_runtime(listener, enabled=False))
    before = set(asyncio.all_tasks())

    async with _close_services_on_shutdown(app):
        await asyncio.sleep(0.05)
        assert set(asyncio.all_tasks()) == before

    assert not listener.started.is_set()


async def test_el_lifespan_arranca_el_listener_y_espera_a_que_cierre() -> None:
    listener = _FakeListener()
    app = _app_with(_runtime(listener))

    async with _close_services_on_shutdown(app):
        await asyncio.wait_for(listener.started.wait(), timeout=2)
        names = {t.get_name() for t in asyncio.all_tasks()}
        assert {"realtime-listener", "realtime-queue-monitor"} <= names

    # Se esperó a que cerrara, no sólo se canceló.
    assert listener.closed is True
    names = {t.get_name() for t in asyncio.all_tasks()}
    assert not names & {"realtime-listener", "realtime-queue-monitor"}


async def test_sin_runtime_el_lifespan_no_hace_nada() -> None:
    assert start_realtime(None) == []
    await stop_realtime([])


async def test_el_sondeo_registra_la_ocupacion(caplog: pytest.LogCaptureFixture) -> None:
    calls = 0

    async def read_queue_usage() -> float:
        nonlocal calls
        calls += 1
        return 0.75

    async def stop_after_first(_seconds: float) -> None:
        raise asyncio.CancelledError

    caplog.set_level(logging.INFO)
    with pytest.raises(asyncio.CancelledError):
        await run_queue_usage_monitor(read_queue_usage, sleep=stop_after_first)

    assert calls == 1
    assert any("75 %" in record.getMessage() for record in caplog.records)


async def test_un_fallo_del_sondeo_no_para_el_bucle(caplog: pytest.LogCaptureFixture) -> None:
    calls = 0

    async def read_queue_usage() -> float:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("password=secreto")
        return 0.1

    async def sleep(_seconds: float) -> None:
        if calls >= 2:
            raise asyncio.CancelledError

    caplog.set_level(logging.INFO)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(run_queue_usage_monitor(read_queue_usage, sleep=sleep), timeout=2)

    assert calls == 2
    text = " ".join(record.getMessage() for record in caplog.records)
    assert "RuntimeError" in text
    assert "secreto" not in text
