"""Cierre del generador de tramas cuando vence el plazo de escritura con tramas
pendientes: el generador queda aparcado en un `yield` y sólo el cierre explícito
da de baja la suscripción del registro."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from melora.interfaces.http.routes import events as events_module
from melora.realtime.hub import HubRegistry
from melora.realtime.listener import AccountLinkChange
from melora.realtime.stream_registry import StreamRegistry

from tests.unit.test_events_route import USER, FakeLiveness, FakeReader, _app, _until
from tests.unit.test_events_write_deadline import SCOPE, _never_disconnects

TIMEOUT = 5.0
WRITE_DEADLINE = 0.6
# FastAPI intercala dos búferes entre el generador de tramas y el `send`; hacen falta
# más eventos que huecos para que el generador quede parado en su `yield`.
PENDING_EVENTS = 8


@pytest.fixture
async def hub_registry() -> AsyncIterator[HubRegistry]:
    registry = HubRegistry(reader=FakeReader())
    try:
        yield registry
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)


async def test_el_plazo_con_tramas_pendientes_libera_la_suscripcion_por_el_cierre_del_generador(
    hub_registry: HubRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_module, "SSE_WRITE_DEADLINE_SECONDS", WRITE_DEADLINE)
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

    scope = dict(SCOPE)
    request = asyncio.create_task(app(scope, _never_disconnects, send))
    # Según la versión de FastAPI, el segundo cuerpo (el que se bloquea) llega a la vez que el primero.
    await asyncio.wait_for(_until(lambda: bodies_written >= 1 and len(hub_registry) == 1), TIMEOUT)

    for _ in range(PENDING_EVENTS):
        hub_registry.notify_account_link_changes([AccountLinkChange(user_id=USER, state="linked")])
        await asyncio.sleep(0.02)

    # Sin esto la prueba no demuestra nada: el generador debe estar parado en un
    # `yield` (sin ninguna espera en curso), donde sólo `aclose` lo puede cerrar.
    frames = scope["melora.close_event_frames"].__self__
    assert frames.ag_frame is not None
    assert frames.ag_await is None
    assert not request.done()

    # La ruta puede acabar con un grupo de excepciones por el corte; aquí sólo importa
    # que acabe y que lo hecho al cerrar deje el registro vacío.
    done, _ = await asyncio.wait({request}, timeout=TIMEOUT)
    assert done
    request.exception()

    await asyncio.wait_for(_until(lambda: len(streams) == 0), TIMEOUT)
    await asyncio.wait_for(_until(lambda: len(hub_registry) == 0), TIMEOUT)
