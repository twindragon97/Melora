"""M24c-1b S2a: el listener escucha `melora_scheduler` (aviso vacío) y lo entrega al gancho de la API."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest

from melora.realtime.hub import HubRegistry
from melora.realtime.listener import (
    SCHEDULER_CHANNEL,
    RealtimeListener,
    is_valid_scheduler_payload,
)

TIMEOUT = 2.0


class _Connection:
    def __init__(self) -> None:
        self.listeners: dict[str, Any] = {}

    def add_termination_listener(self, callback: object) -> None:
        pass

    async def add_listener(self, channel: str, callback: Any) -> None:
        self.listeners[channel] = callback

    async def execute(self, query: str, timeout: float | None = None) -> str:
        return "SELECT 1"

    async def close(self, timeout: float | None = None) -> None:
        pass

    def deliver(self, channel: str, payload: str) -> None:
        self.listeners[channel](self, 1, channel, payload)


async def _start(on_scheduler_changed: Any) -> tuple["asyncio.Task[None]", _Connection]:
    connection = _Connection()

    async def connect() -> _Connection:
        return connection

    listener = RealtimeListener(
        connect=connect,
        on_downloads_changed=lambda: None,
        on_progress=lambda _notice: None,
        on_reconnect=lambda: None,
        on_scheduler_changed=on_scheduler_changed,
    )
    task = asyncio.create_task(listener.run())

    async def poll() -> None:
        while SCHEDULER_CHANNEL not in connection.listeners and on_scheduler_changed is not None:
            await asyncio.sleep(0.001)
        while len(connection.listeners) < 2:
            await asyncio.sleep(0.001)

    await asyncio.wait_for(poll(), TIMEOUT)
    return task, connection


async def _stop(task: "asyncio.Task[None]") -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, TIMEOUT)


def test_el_aviso_del_planificador_solo_admite_payload_vacio() -> None:
    assert is_valid_scheduler_payload("") is True
    assert is_valid_scheduler_payload(" ") is False
    assert is_valid_scheduler_payload("{}") is False
    assert is_valid_scheduler_payload(None) is False


async def test_un_aviso_vacio_llega_al_gancho() -> None:
    calls: list[None] = []
    task, connection = await _start(lambda: calls.append(None))
    connection.deliver(SCHEDULER_CHANNEL, "")
    connection.deliver(SCHEDULER_CHANNEL, "")
    await _stop(task)
    assert SCHEDULER_CHANNEL == "melora_scheduler"
    assert len(calls) == 2


async def test_un_aviso_con_carga_se_descarta_sin_repetirla(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls: list[None] = []
    caplog.set_level(logging.WARNING)
    task, connection = await _start(lambda: calls.append(None))
    connection.deliver(SCHEDULER_CHANNEL, "secreto-del-atacante")
    await _stop(task)
    assert calls == []
    assert "secreto-del-atacante" not in caplog.text
    assert "melora_scheduler" in caplog.text


async def test_sin_gancho_no_se_escucha_el_canal() -> None:
    task, connection = await _start(None)
    await _stop(task)
    assert SCHEDULER_CHANNEL not in connection.listeners


async def test_un_gancho_que_falla_no_detiene_la_escucha(caplog: pytest.LogCaptureFixture) -> None:
    calls: list[None] = []

    def hook() -> None:
        calls.append(None)
        if len(calls) == 1:
            raise RuntimeError("boom")

    caplog.set_level(logging.ERROR)
    task, connection = await _start(hook)
    connection.deliver(SCHEDULER_CHANNEL, "")
    connection.deliver(SCHEDULER_CHANNEL, "")
    await _stop(task)
    assert len(calls) == 2


async def test_el_registro_cuenta_el_aviso_aunque_no_haya_hubs() -> None:
    registry = HubRegistry(reader=None)  # type: ignore[arg-type]
    registry.notify_scheduler_changed()
    registry.notify_scheduler_changed()
    assert registry.scheduler_notices == 2
