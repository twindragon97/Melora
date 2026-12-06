"""Plazo de escritura del stream SSE: un cliente que deja de leer no retiene la
conexión, el sitio del registro ni la suscripción al hub."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator

import pytest
from fastapi.sse import _PING_INTERVAL
from starlette.requests import ClientDisconnect

from melora.interfaces.http.routes import events as events_module
from melora.realtime.hub import HubRegistry
from melora.realtime.listener import AccountLinkChange
from melora.realtime.stream_registry import StreamRegistry, StreamTicket

from tests.unit.test_events_route import USER, FakeLiveness, FakeReader, _app, _until

TIMEOUT = 5.0
SHORT_DEADLINE = 0.2
# Con tramas pendientes el plazo debe dejar tiempo a que se acumulen antes de saltar.
PENDING_DEADLINE = 0.6
# FastAPI intercala dos búferes entre el generador y el `send`: hacen falta más eventos que huecos.
PENDING_EVENTS = 8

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


async def _run_blocked_client(
    hub_registry: HubRegistry, streams: StreamRegistry
) -> None:
    app = _app(hub_registry, FakeLiveness(), expires_in=600.0, registry=streams)

    async def send(message: dict[str, object]) -> None:
        if message["type"] == "http.response.body":
            await asyncio.Event().wait()

    await asyncio.wait_for(app(dict(SCOPE), _never_disconnects, send), TIMEOUT)


async def test_una_excepcion_ajena_tras_el_plazo_no_se_traga(
    hub_registry: HubRegistry,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(events_module, "SSE_WRITE_DEADLINE_SECONDS", SHORT_DEADLINE)

    def failing_release(self: StreamTicket) -> None:
        raise RuntimeError("fallo del desmontaje")

    monkeypatch.setattr(StreamTicket, "release", failing_release)

    with caplog.at_level(logging.WARNING, logger=events_module.logger.name):
        with pytest.raises(RuntimeError, match="fallo del desmontaje"):
            await _run_blocked_client(hub_registry, StreamRegistry())

    cut_warnings = [
        r for r in caplog.records if "Stream SSE cortado" in r.getMessage()
    ]
    assert len(cut_warnings) == 1


async def test_el_corte_con_tramas_pendientes_termina_sin_excepcion_y_con_un_aviso(
    hub_registry: HubRegistry,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(events_module, "SSE_WRITE_DEADLINE_SECONDS", PENDING_DEADLINE)
    streams = StreamRegistry()
    app = _app(hub_registry, FakeLiveness(), expires_in=600.0, registry=streams)
    bodies_written = 0

    async def send(message: dict[str, object]) -> None:
        nonlocal bodies_written
        if message["type"] != "http.response.body":
            return
        bodies_written += 1
        if bodies_written > 1:
            await asyncio.Event().wait()

    with caplog.at_level(logging.WARNING, logger=events_module.logger.name):
        request = asyncio.create_task(app(dict(SCOPE), _never_disconnects, send))
        await asyncio.wait_for(
            _until(lambda: bodies_written == 1 and len(hub_registry) == 1), TIMEOUT
        )
        for _ in range(PENDING_EVENTS):
            hub_registry.notify_account_link_changes(
                [AccountLinkChange(user_id=USER, state="linked")]
            )
            await asyncio.sleep(0.02)
        await asyncio.wait_for(request, TIMEOUT)

    cut_warnings = [r for r in caplog.records if "Stream SSE cortado" in r.getMessage()]
    assert len(cut_warnings) == 1
    await asyncio.wait_for(_until(lambda: len(streams) == 0), TIMEOUT)
    await asyncio.wait_for(_until(lambda: len(hub_registry) == 0), TIMEOUT)


async def test_el_corte_por_plazo_deja_un_aviso_sin_ip_ni_token(
    hub_registry: HubRegistry,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(events_module, "SSE_WRITE_DEADLINE_SECONDS", SHORT_DEADLINE)

    with caplog.at_level(logging.WARNING, logger=events_module.logger.name):
        await _run_blocked_client(hub_registry, StreamRegistry())

    warnings = [r for r in caplog.records if r.name == events_module.logger.name]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert re.search(r"Stream SSE cortado: .*plazo", message)
    assert f"user_id={USER}" in message
    assert "127.0.0.1" not in message
    assert "token" not in message.lower()


async def test_con_asgi_2_4_el_plazo_llega_como_client_disconnect_y_se_avisa(
    hub_registry: HubRegistry,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(events_module, "SSE_WRITE_DEADLINE_SECONDS", SHORT_DEADLINE)
    scope = {**SCOPE, "asgi": {"version": "3.0", "spec_version": "2.4"}}
    app = _app(hub_registry, FakeLiveness(), expires_in=600.0, registry=StreamRegistry())

    async def send(message: dict[str, object]) -> None:
        if message["type"] == "http.response.body":
            await asyncio.Event().wait()

    with caplog.at_level(logging.WARNING, logger=events_module.logger.name):
        await asyncio.wait_for(app(scope, _never_disconnects, send), TIMEOUT)

    warnings = [r for r in caplog.records if r.name == events_module.logger.name]
    assert len(warnings) == 1
    assert re.search(r"Stream SSE cortado: .*plazo", warnings[0].getMessage())


class _UnrelatedDisconnect(ClientDisconnect):
    """Un `ClientDisconnect` que nunca lleva contexto ni causa, por mucho que se lance
    mientras se maneja otra excepción."""

    @property
    def __context__(self) -> BaseException | None:  # type: ignore[override]
        return None

    @__context__.setter
    def __context__(self, value: BaseException | None) -> None:
        pass


async def test_con_asgi_2_4_un_client_disconnect_ajeno_al_plazo_no_se_traga(
    hub_registry: HubRegistry,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(events_module, "SSE_WRITE_DEADLINE_SECONDS", SHORT_DEADLINE)

    def failing_release(self: StreamTicket) -> None:
        raise _UnrelatedDisconnect()

    monkeypatch.setattr(StreamTicket, "release", failing_release)
    scope = {**SCOPE, "asgi": {"version": "3.0", "spec_version": "2.4"}}
    app = _app(hub_registry, FakeLiveness(), expires_in=600.0, registry=StreamRegistry())

    async def send(message: dict[str, object]) -> None:
        if message["type"] == "http.response.body":
            await asyncio.Event().wait()

    with caplog.at_level(logging.WARNING, logger=events_module.logger.name):
        with pytest.raises(ClientDisconnect):
            await asyncio.wait_for(app(scope, _never_disconnects, send), TIMEOUT)

    warnings = [r for r in caplog.records if r.name == events_module.logger.name]
    assert len(warnings) == 1


async def test_un_fallo_de_close_frames_no_tapa_la_excepcion_original(
    hub_registry: HubRegistry, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(events_module, "SSE_WRITE_DEADLINE_SECONDS", SHORT_DEADLINE)

    def failing_release(self: StreamTicket) -> None:
        raise RuntimeError("fallo original")

    async def failing_close() -> None:
        raise ValueError("fallo al cerrar")

    monkeypatch.setattr(StreamTicket, "release", failing_release)
    real_supervise = events_module.supervise_event_stream

    def supervise_with_failing_close(**kwargs: object) -> object:
        frames = real_supervise(**kwargs)  # type: ignore[arg-type]
        original_aclose = frames.aclose

        async def aclose() -> None:
            await original_aclose()
            await failing_close()

        return _FramesProxy(frames, aclose)

    monkeypatch.setattr(events_module, "supervise_event_stream", supervise_with_failing_close)

    with caplog.at_level(logging.WARNING, logger=events_module.logger.name):
        with pytest.raises(RuntimeError, match="fallo original"):
            await _run_blocked_client(hub_registry, StreamRegistry())

    assert any(r.exc_info and r.exc_info[0] is ValueError for r in caplog.records)


class _FramesProxy:
    def __init__(self, frames: AsyncIterator[object], aclose: object) -> None:
        self._frames = frames
        self.aclose = aclose

    def __aiter__(self) -> AsyncIterator[object]:
        return self._frames.__aiter__()


def test_el_plazo_cubre_dos_latidos_de_fastapi() -> None:
    assert events_module.SSE_WRITE_DEADLINE_SECONDS == _PING_INTERVAL * 2
