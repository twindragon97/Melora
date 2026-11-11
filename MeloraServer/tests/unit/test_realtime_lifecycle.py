"""Arranque, parada y sondeo de la cola del listener en el lifespan (M19 S6b)."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI

from melora.interfaces.http.app import _close_services_on_shutdown
from melora.media.artwork_interest import ArtworkInterest
from melora.realtime.admin_account_interest import AdminAccountInterest
from melora.realtime.admin_queue_interest import AdminQueueInterest
from melora.realtime.lifecycle import (
    RealtimeRuntime,
    build_realtime_runtime,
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
        artwork_interest=ArtworkInterest(),
        admin_queue_interest=AdminQueueInterest(),
        admin_account_interest=AdminAccountInterest(),
    )


def _app_with(runtime: RealtimeRuntime) -> FastAPI:
    app = FastAPI()
    app.state.realtime = runtime
    return app


def _built_runtime(*, with_hubs: bool) -> RealtimeRuntime:
    # `settings` y `engine` sólo se usan al conectar, que aquí no ocurre.
    return build_realtime_runtime(
        settings=MagicMock(),
        engine=MagicMock(),
        enabled=True,
        build_reader=(lambda _cache: MagicMock()) if with_hubs else None,
    )


def test_the_hubs_and_the_runtime_share_one_admin_queue_interest() -> None:
    runtime = _built_runtime(with_hubs=True)

    assert runtime.hubs is not None
    assert runtime.hubs.admin_queue_interest is runtime.admin_queue_interest


@pytest.mark.parametrize("with_hubs", [True, False])
def test_finishing_the_subscription_clears_the_admin_queue_interest(with_hubs: bool) -> None:
    runtime = _built_runtime(with_hubs=with_hubs)
    runtime.admin_queue_interest.register(uuid.UUID(int=11), uuid.UUID(int=1))
    assert runtime.admin_queue_interest.sessions()

    runtime.listener._on_listening()

    assert runtime.admin_queue_interest.sessions() == {}


def test_the_hubs_and_the_runtime_share_one_admin_account_interest() -> None:
    runtime = _built_runtime(with_hubs=True)

    assert runtime.hubs is not None
    assert runtime.hubs.admin_account_interest is runtime.admin_account_interest


@pytest.mark.parametrize("with_hubs", [True, False])
def test_finishing_the_subscription_clears_the_admin_account_interest(with_hubs: bool) -> None:
    runtime = _built_runtime(with_hubs=with_hubs)
    account = uuid.UUID(int=21)
    runtime.admin_account_interest.register(uuid.UUID(int=11), uuid.UUID(int=1), account)
    assert runtime.admin_account_interest.sessions_for(account)

    runtime.listener._on_listening()

    assert runtime.admin_account_interest.sessions_for(account) == {}


@pytest.mark.parametrize("with_hubs", [True, False])
def test_a_reconnection_alone_does_not_clear_the_admin_queue_interest(with_hubs: bool) -> None:
    runtime = _built_runtime(with_hubs=with_hubs)
    runtime.admin_queue_interest.register(uuid.UUID(int=11), uuid.UUID(int=1))

    runtime.listener._on_reconnect()

    assert runtime.admin_queue_interest.sessions()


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


class _DyingListener:
    """Muere con una excepción propia (no una cancelación) nada más arrancar."""

    async def run(self) -> None:
        raise RuntimeError("host=secret-host")


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_stop_realtime_absorbs_a_task_that_already_died(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = _app_with(_runtime(_DyingListener()))
    caplog.set_level(logging.DEBUG)
    tasks = start_realtime(app.state.realtime)
    await _settle()

    await asyncio.wait_for(stop_realtime(tasks), timeout=2)

    assert "RuntimeError" in caplog.text
    assert "secret-host" not in caplog.text


async def test_a_task_dying_unexpectedly_is_logged_by_type_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR)
    tasks = start_realtime(_runtime(_DyingListener()))
    await _settle()

    died = [r for r in caplog.records if "murió inesperadamente" in r.getMessage()]
    assert len(died) == 1
    assert "realtime-listener" in died[0].getMessage()
    assert "RuntimeError" in died[0].getMessage()
    assert "secret-host" not in caplog.text
    await stop_realtime(tasks)


async def test_a_clean_cancellation_is_not_reported_as_a_death(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR)
    listener = _FakeListener()
    tasks = start_realtime(_runtime(listener))
    await asyncio.wait_for(listener.started.wait(), timeout=2)
    await stop_realtime(tasks)
    assert "murió inesperadamente" not in caplog.text


async def test_a_dead_listener_does_not_skip_closing_the_resolution_service() -> None:
    class _Service:
        closed = False

        async def aclose(self) -> None:
            self.closed = True

    service = _Service()
    app = _app_with(_runtime(_DyingListener()))
    app.state.resolution_service = service

    async with _close_services_on_shutdown(app):
        await _settle()

    assert service.closed is True


async def test_a_failing_drainer_stop_does_not_prevent_stopping_the_listener(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import melora.interfaces.http.app as app_module

    async def failing_stop(_task: object) -> None:
        raise RuntimeError("drainer stuck")

    monkeypatch.setattr(app_module, "_stop_bulk_drainer", failing_stop)
    listener = _FakeListener()
    app = _app_with(_runtime(listener))

    async with _close_services_on_shutdown(app):
        await asyncio.wait_for(listener.started.wait(), timeout=2)

    assert listener.closed is True


async def test_a_reconnection_marks_the_user_hubs_for_the_lost_scheduler_notices() -> None:
    runtime = _built_runtime(with_hubs=True)
    assert runtime.hubs is not None
    marked: list[None] = []

    class _Hub:
        def mark_dirty(self) -> None:
            marked.append(None)

        def deliver_event(self, event: object) -> None:
            return None

        def cancel(self) -> "asyncio.Task[None]":
            async def done() -> None:
                return None

            return asyncio.create_task(done())

    runtime.hubs._hubs[uuid.UUID(int=1)] = _Hub()  # type: ignore[assignment]

    runtime.listener._on_reconnect()
    for _ in range(30):
        await asyncio.sleep(0)

    assert marked
    assert runtime.hubs.scheduler_notices == 0
    await runtime.hubs.shutdown()
