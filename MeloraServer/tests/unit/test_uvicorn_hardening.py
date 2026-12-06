"""`entrypoints/api_entrypoint.py`: opciones explícitas al arrancar Uvicorn.

Revisión de seguridad de M2:

- **A3**: `proxy_headers` es `True` por defecto en Uvicorn. Con eso, su
  `ProxyHeadersMiddleware` reescribe `scope["client"]` a partir de
  `X-Forwarded-For` cuando el origen encaja con `forwarded_allow_ips`, lo
  que contradice el docstring de `rate_limit.py` ("no se lee
  `X-Forwarded-For`") y, si `forwarded_allow_ips` se ampliara alguna vez,
  dejaría que cualquiera falseara su IP y esquivara el límite de peticiones.
  Reproducido con `FORWARDED_ALLOW_IPS='*'` (una variable de entorno, sin
  tocar código de Melora): tres cabeceras `X-Forwarded-For` distintas caían
  en tres cubos distintos del limitador. `proxy_headers=False` explícito
  hace que esa decisión la sostenga el código, no un valor por defecto.
- **A6 (punto 3)**: `server_header` es `True` por defecto; sin `False`
  explícito, toda respuesta anuncia `Server: uvicorn` a cualquier anónimo.

No se puede arrancar el servidor de verdad en una prueba (abre un socket y
bloquea), así que `ShutdownAwareServer.run` se sustituye por un doble que
captura la `Config` con la que se construyó y `create_app` por uno que
recuerda el evento de apagado; `_prepare` también se sustituye para no depender de
PostgreSQL.
"""

from __future__ import annotations

import asyncio
import dataclasses
import signal
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from melora.entrypoints import api_entrypoint
from melora.platform.config import DatabaseRoleCredentials, Settings
from melora.platform.logging import MediaTicketRedactionFilter


def _settings() -> Settings:
    return Settings(
        db_host="postgres",
        db_port=5432,
        db_name="melora",
        db_owner=DatabaseRoleCredentials(user="melora_owner", password="secreta-owner"),
        db_app=DatabaseRoleCredentials(user="melora_app", password="secreta-app"),
        db_worker=DatabaseRoleCredentials(user="melora_worker", password="secreta-worker"),
        api_host="127.0.0.1",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=15,
    )


async def _fake_prepare_skips_the_database(_settings: Settings) -> None:
    return None


class _Captured:
    def __init__(self) -> None:
        self.config: uvicorn.Config | None = None
        self.server: api_entrypoint.ShutdownAwareServer | None = None
        self.app_shutdown_event: asyncio.Event | None = None
        self.app = object()


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Captured:
    result = _Captured()
    # La carpeta de media real depende de la máquina: se apunta a una carpeta propia legible.
    monkeypatch.setattr(api_entrypoint, "DEFAULT_MEDIA_ROOT", tmp_path)

    def _fake_create_app(*, shutdown_event: asyncio.Event, restore_stop_event: asyncio.Event) -> object:
        result.app_shutdown_event = shutdown_event
        return result.app

    def _fake_run(self: api_entrypoint.ShutdownAwareServer, sockets: object = None) -> None:
        result.server = self
        result.config = self.config
        self.started = True

    monkeypatch.setattr(api_entrypoint, "_prepare", _fake_prepare_skips_the_database)
    monkeypatch.setattr(api_entrypoint, "create_app", _fake_create_app)
    monkeypatch.setattr(api_entrypoint.ShutdownAwareServer, "run", _fake_run)
    return result


def test_uvicorn_runs_with_proxy_headers_and_server_header_disabled(captured: _Captured) -> None:
    exit_code = api_entrypoint.run(_settings())

    assert exit_code == 0
    assert captured.config is not None
    assert captured.config.proxy_headers is False
    assert captured.config.server_header is False


def test_con_proxies_de_confianza_uvicorn_lee_las_cabeceras_solo_de_esa_lista(captured: _Captured) -> None:
    serving_settings = dataclasses.replace(_settings(), trusted_proxies=("172.18.0.0/16", "::1"))

    api_entrypoint.run(serving_settings)

    assert captured.config is not None
    assert captured.config.proxy_headers is True
    assert captured.config.forwarded_allow_ips == "172.18.0.0/16,::1"


def test_el_log_de_acceso_de_uvicorn_redacta_el_ticket_de_medios(captured: _Captured) -> None:
    """El MediaTicket va en la URL y Uvicorn registra la ruta con su query."""
    api_entrypoint.run(_settings())

    assert captured.config is not None
    log_config = captured.config.log_config
    attached = log_config["handlers"]["access"]["filters"]
    assert attached
    for name in attached:
        assert log_config["filters"][name]["()"] is MediaTicketRedactionFilter


def test_uvicorn_no_activa_websockets_porque_registrarian_la_ip_completa(captured: _Captured) -> None:
    api_entrypoint.run(_settings())

    assert captured.config is not None
    assert captured.config.ws == "none"


def test_la_app_se_pasa_construida_sin_factory_y_con_diez_segundos_de_cierre(
    captured: _Captured,
) -> None:
    """M19 S9c: el evento de apagado tiene que ser el mismo en la app y en el servidor."""
    api_entrypoint.run(_settings())

    assert captured.config is not None and captured.server is not None
    assert captured.config.app is captured.app
    assert captured.config.factory is False
    assert captured.config.timeout_graceful_shutdown == 10
    assert captured.app_shutdown_event is not None
    assert captured.server._shutdown_event is captured.app_shutdown_event


def test_un_servidor_que_no_llega_a_started_sale_con_el_codigo_de_fallo_de_arranque(
    captured: _Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R13-M1: `uvicorn.run` sale con 3 si no arrancó; `Server.run()` directo no."""

    def _run_that_never_starts(self: api_entrypoint.ShutdownAwareServer, sockets: object = None) -> None:
        self.started = False

    monkeypatch.setattr(api_entrypoint.ShutdownAwareServer, "run", _run_that_never_starts)

    assert api_entrypoint.run(_settings()) == 3


def test_una_parada_por_restauracion_sale_con_su_propio_codigo_distinto_de_cero(
    captured: _Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M25 P4: aunque el servidor hubiera arrancado (`started`), parar por restauración no es salir con 0."""

    def _run_stopped_for_restore(self: api_entrypoint.ShutdownAwareServer, sockets: object = None) -> None:
        self.started = True
        self.stopped_for_restore = True

    monkeypatch.setattr(api_entrypoint.ShutdownAwareServer, "run", _run_stopped_for_restore)

    assert api_entrypoint.run(_settings()) == api_entrypoint.RESTORE_DETECTED_EXIT_CODE != 3


def test_un_fallo_de_arranque_no_se_tapa_con_el_codigo_de_restauracion(
    captured: _Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A-5: si la señal de restauración llega mientras el arranque falla, manda el 3 (`STARTUP_FAILURE`)."""

    def _run_failing_while_restore_signalled(
        self: api_entrypoint.ShutdownAwareServer, sockets: object = None
    ) -> None:
        self.started = False
        self.stopped_for_restore = True

    monkeypatch.setattr(api_entrypoint.ShutdownAwareServer, "run", _run_failing_while_restore_signalled)

    assert api_entrypoint.run(_settings()) == api_entrypoint.STARTUP_FAILURE_EXIT_CODE == 3


def test_ctrl_c_sale_limpio_sin_propagar_keyboard_interrupt(
    captured: _Captured, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _run_interrupted(self: api_entrypoint.ShutdownAwareServer, sockets: object = None) -> None:
        self.started = True
        raise KeyboardInterrupt

    monkeypatch.setattr(api_entrypoint.ShutdownAwareServer, "run", _run_interrupted)

    assert api_entrypoint.run(_settings()) == 0


def test_un_fallo_al_construir_la_app_sale_con_codigo_distinto_de_cero_sin_traza(
    captured: _Captured, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _broken_create_app(*, shutdown_event: asyncio.Event, restore_stop_event: asyncio.Event) -> object:
        raise RuntimeError("clave-secreta-en-el-mensaje")

    monkeypatch.setattr(api_entrypoint, "create_app", _broken_create_app)

    assert api_entrypoint.run(_settings()) == 1
    assert captured.server is None
    assert all(record.exc_info is None for record in caplog.records)
    assert "clave-secreta-en-el-mensaje" not in caplog.text


def _server(shutdown_event: asyncio.Event) -> api_entrypoint.ShutdownAwareServer:
    config = uvicorn.Config(object(), log_config=None)
    return api_entrypoint.ShutdownAwareServer(config, shutdown_event)


def test_handle_exit_activa_el_evento_de_apagado_y_el_apagado_de_uvicorn() -> None:
    event = asyncio.Event()
    server = _server(event)

    server.handle_exit(signal.SIGTERM, None)

    assert event.is_set()
    assert server.should_exit is True


async def test_handle_exit_con_el_bucle_en_marcha_despierta_a_quien_espera_el_evento() -> None:
    event = asyncio.Event()
    server = _server(event)
    server._loop = asyncio.get_running_loop()
    waiter = asyncio.create_task(event.wait())
    await asyncio.sleep(0)

    server.handle_exit(signal.SIGINT, None)

    await asyncio.wait_for(waiter, 3.0)
