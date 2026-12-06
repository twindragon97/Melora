"""Plazo de escritura del stream SSE: un cliente que deja de leer no retiene la
conexión, el sitio del registro ni la suscripción al hub."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from melora.interfaces.http.routes import events as events_module
from melora.realtime.hub import HubRegistry
from melora.realtime.stream_registry import StreamRegistry

from tests.unit.test_events_route import FakeLiveness, FakeReader, _app, _until

TIMEOUT = 5.0
SHORT_DEADLINE = 0.2

SCOPE = {
    "type": "http",
    "asgi": {"version": "3.0"},
    "http_version": "1.1",
    "method": "GET",
    "scheme": "http",
    "path": "/api/v1/events",
    "raw_path": b"/api/v1/events",
    "query_string": b"",
    "root_path": "",
    "headers": [(b"host", b"testserver")],
    "client": ("127.0.0.1", 1234),
    "server": ("testserver", 80),
}


@pytest.fixture
async def hub_registry() -> AsyncIterator[HubRegistry]:
    registry = HubRegistry(reader=FakeReader())
    try:
        yield registry
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)


async def _never_disconnects() -> dict[str, object]:
    await asyncio.Event().wait()
    raise AssertionError("unreachable")


async def test_un_cliente_que_no_lee_pierde_el_stream_pasado_el_plazo(
    hub_registry: HubRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_module, "SSE_WRITE_DEADLINE_SECONDS", SHORT_DEADLINE)
    streams = StreamRegistry()
    app = _app(hub_registry, FakeLiveness(), expires_in=600.0, registry=streams)
    sent: list[str] = []

    async def send(message: dict[str, object]) -> None:
        sent.append(str(message["type"]))
        if message["type"] == "http.response.body":
            await asyncio.Event().wait()

    request = asyncio.create_task(app(dict(SCOPE), _never_disconnects, send))
    await asyncio.wait_for(_until(lambda: len(streams) == 1), TIMEOUT)

    await asyncio.wait_for(request, TIMEOUT)

    assert sent == ["http.response.start", "http.response.body"]
    await asyncio.wait_for(_until(lambda: len(streams) == 0), TIMEOUT)
    await asyncio.wait_for(_until(lambda: len(hub_registry) == 0), TIMEOUT)


async def test_un_cliente_que_lee_no_ve_cambiar_el_stream(
    hub_registry: HubRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_module, "SSE_WRITE_DEADLINE_SECONDS", SHORT_DEADLINE)
    streams = StreamRegistry()
    shutdown = asyncio.Event()
    app = _app(
        hub_registry, FakeLiveness(), expires_in=600.0, registry=streams, shutdown_event=shutdown
    )
    body = bytearray()

    async def send(message: dict[str, object]) -> None:
        await asyncio.sleep(0)
        if message["type"] == "http.response.body":
            body.extend(message.get("body", b""))  # type: ignore[arg-type]

    request = asyncio.create_task(app(dict(SCOPE), _never_disconnects, send))
    await asyncio.wait_for(_until(lambda: len(streams) == 1 and b"hello" in body), TIMEOUT)
    await asyncio.sleep(SHORT_DEADLINE * 2)
    assert not request.done()

    shutdown.set()
    await asyncio.wait_for(request, TIMEOUT)
    assert b"stream_closing" in body
    assert len(streams) == 0
    assert len(hub_registry) == 0


def test_el_plazo_cubre_al_menos_dos_latidos() -> None:
    assert events_module.SSE_WRITE_DEADLINE_SECONDS >= 30.0
