"""El plazo de escritura del stream `/events` con una conexión TCP real que no lee.

Un uvicorn real sirve la app; un socket crudo con búfer de recepción mínimo manda la petición y
no vuelve a leer. Se publican eventos grandes hasta que la escritura del servidor se bloquea; al
vencer el plazo (parcheado a pocos segundos) el stream se corta y se liberan el sitio del registro
y la suscripción al hub.

Que el socket TCP siga abierto tras el corte no se afirma: es lo que ASGI permite y lo que se mide
(se imprime con `-s`).
"""

from __future__ import annotations

import asyncio
import logging
import socket
import time

import pytest

from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.interfaces.http.routes import events as events_routes
from melora.platform.config import Settings
from melora.realtime.hub import PLAYLIST_IMPORT_CHANGED, HubEvent
from tests.integration.test_catalog_own_download_state import _TRUNCATE, _client, _owner_execute
from tests.integration.test_list_download_progress import _PREFIX, _account, _login

pytestmark = pytest.mark.asyncio

DEADLINE_SECONDS = 1.5
WAIT_SECONDS = 20.0
PAD_BYTES = 60_000
RECEIVE_BUFFER_BYTES = 1024


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    async def clean() -> None:
        await _owner_execute(test_db_env, _TRUNCATE)
        await _owner_execute(test_db_env, "TRUNCATE audit_event")
        await _owner_execute(
            test_db_env, f"DELETE FROM app_user WHERE username LIKE '{_PREFIX}%'"
        )

    await apply_migrations()
    await clean()
    yield
    await clean()


async def _wait_until(condition, seconds: float = WAIT_SECONDS) -> None:
    async def poll() -> None:
        while not condition():
            await asyncio.sleep(0.05)

    await asyncio.wait_for(poll(), seconds)


async def _start_uvicorn(app):
    import uvicorn

    config = uvicorn.Config(
        app, host="127.0.0.1", port=0, lifespan="off", log_level="warning",
        timeout_graceful_shutdown=2,
    )
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve())
    try:
        await _wait_until(lambda: server.started)
        port = server.servers[0].sockets[0].getsockname()[1]
    except BaseException:
        server.should_exit = True
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)
        raise
    return server, serving, port


async def test_el_plazo_de_escritura_libera_registro_y_hub_con_un_cliente_que_no_lee(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(events_routes, "SSE_WRITE_DEADLINE_SECONDS", DEADLINE_SECONDS)
    account, user_id = await _account(test_db_env, "deadline")
    app = create_app(settings=test_db_env)
    hubs = app.state.realtime.hubs
    registry = app.state.stream_registry
    loop = asyncio.get_running_loop()

    async with _client(app) as client:
        headers = await _login(client, account)

    server, serving, port = await _start_uvicorn(app)
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RECEIVE_BUFFER_BYTES)
        sock.setblocking(False)
        await loop.sock_connect(sock, ("127.0.0.1", port))
        request = "GET /api/v1/events HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept: text/event-stream\r\n"
        request += "".join(f"{name}: {value}\r\n" for name, value in headers.items()) + "\r\n"
        await loop.sock_sendall(sock, request.encode())

        await _wait_until(
            lambda: (hub := hubs.hub_of(user_id)) is not None and hub.subscriber_count == 1
        )
        assert len(registry) == 1

        padding = "x" * PAD_BYTES
        caplog.set_level(logging.WARNING, logger=events_routes.logger.name)
        started = time.monotonic()
        sent = 0

        def cut_logged() -> bool:
            return any("Stream SSE cortado" in record.getMessage() for record in caplog.records)

        # Sin leer nunca desde el cliente: se publica hasta que la escritura se bloquea y el plazo vence.
        while not cut_logged():
            assert time.monotonic() - started < WAIT_SECONDS, f"sin corte tras {sent} eventos"
            hub = hubs.hub_of(user_id)
            if hub is not None:
                hub.deliver_event(
                    HubEvent(PLAYLIST_IMPORT_CHANGED, {"pad": padding, "n": sent})
                )
            sent += 1
            await asyncio.sleep(0.01)
        cut_after = time.monotonic() - started

        record = next(r for r in caplog.records if "Stream SSE cortado" in r.getMessage())
        assert str(user_id) in record.getMessage()
        await _wait_until(lambda: len(registry) == 0)
        await _wait_until(lambda: len(hubs) == 0)
        assert hubs.hub_of(user_id) is None
        print(f"\nCorte tras {cut_after:.2f} s y {sent} eventos de ~{PAD_BYTES} B")

        # Medición, sin afirmar: ¿el servidor cierra el socket una vez cortado?
        drained = 0
        drain_started = time.monotonic()
        outcome = "sigue abierto"
        try:
            while time.monotonic() - drain_started < 15.0:
                chunk = await asyncio.wait_for(loop.sock_recv(sock, 65536), 15.0)
                if not chunk:
                    outcome = "EOF"
                    break
                drained += len(chunk)
        except (asyncio.TimeoutError, ConnectionError) as exc:
            outcome = f"{type(exc).__name__}"
        print(
            f"Socket tras el corte: {outcome} a los "
            f"{time.monotonic() - drain_started:.2f} s, {drained} B drenados"
        )
    finally:
        if sock is not None:
            sock.close()
        server.should_exit = True
        await asyncio.wait_for(serving, WAIT_SECONDS)
