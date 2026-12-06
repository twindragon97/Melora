"""`run()` con y sin puerto de métricas: qué abre, qué cierra y cuándo se niega a servir.

Como en `test_uvicorn_hardening.py`, `_prepare`, `create_app` y `ShutdownAwareServer.run` se sustituyen
por dobles; `start_metrics_server` también, para no abrir sockets reales.
"""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path
from typing import Any

import pytest

from melora.entrypoints import api_entrypoint
from melora.platform.config import DatabaseRoleCredentials, Settings

_METRICS_PORT = 9464


def _settings(metrics_port: int | None) -> Settings:
    return dataclasses.replace(
        Settings(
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
        ),
        metrics_port=metrics_port,
    )


class _FakeMetricsServer:
    def __init__(self) -> None:
        self.stop_calls = 0

    def stop(self) -> None:
        self.stop_calls += 1


class _Calls:
    def __init__(self) -> None:
        self.create_app_kwargs: dict[str, Any] | None = None
        self.start_calls: list[dict[str, Any]] = []
        self.server_run_calls = 0
        self.start_error: OSError | None = None
        self.run_error: BaseException | None = None
        self.metrics_server = _FakeMetricsServer()


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Calls:
    result = _Calls()
    monkeypatch.setattr(api_entrypoint, "DEFAULT_MEDIA_ROOT", tmp_path)

    async def _prepare(_settings: Settings) -> None:
        return None

    def _create_app(**kwargs: Any) -> object:
        result.create_app_kwargs = kwargs
        return object()

    def _start_metrics_server(metrics: object, *, host: str, port: int) -> _FakeMetricsServer:
        result.start_calls.append({"metrics": metrics, "host": host, "port": port})
        if result.start_error is not None:
            raise result.start_error
        return result.metrics_server

    def _server_run(self: api_entrypoint.ShutdownAwareServer, sockets: object = None) -> None:
        result.server_run_calls += 1
        self.started = True
        if result.run_error is not None:
            raise result.run_error

    monkeypatch.setattr(api_entrypoint, "_prepare", _prepare)
    monkeypatch.setattr(api_entrypoint, "create_app", _create_app)
    monkeypatch.setattr(api_entrypoint, "start_metrics_server", _start_metrics_server)
    monkeypatch.setattr(api_entrypoint.ShutdownAwareServer, "run", _server_run)
    return result


def test_un_puerto_de_metricas_ocupado_sale_con_1_sin_servir(
    calls: _Calls, caplog: pytest.LogCaptureFixture
) -> None:
    calls.start_error = OSError("address already in use")

    with caplog.at_level(logging.ERROR):
        exit_code = api_entrypoint.run(_settings(_METRICS_PORT))

    assert exit_code == 1
    assert calls.server_run_calls == 0
    assert "No se pudo abrir el puerto de métricas" in caplog.text


def test_con_el_puerto_abierto_el_cierre_detiene_la_exposicion(calls: _Calls) -> None:
    exit_code = api_entrypoint.run(_settings(_METRICS_PORT))

    assert exit_code == 0
    assert calls.server_run_calls == 1
    assert [call["port"] for call in calls.start_calls] == [_METRICS_PORT]
    assert calls.metrics_server.stop_calls == 1


def test_el_cierre_detiene_la_exposicion_aunque_el_servidor_falle(calls: _Calls) -> None:
    calls.run_error = RuntimeError("fallo del servidor")

    with pytest.raises(RuntimeError, match="fallo del servidor"):
        api_entrypoint.run(_settings(_METRICS_PORT))

    assert calls.metrics_server.stop_calls == 1


def test_con_el_puerto_abierto_la_app_recibe_las_metricas(calls: _Calls) -> None:
    api_entrypoint.run(_settings(_METRICS_PORT))

    assert calls.create_app_kwargs is not None
    assert calls.create_app_kwargs["metrics"] is calls.start_calls[0]["metrics"]


def test_sin_puerto_de_metricas_no_se_crea_nada(calls: _Calls) -> None:
    exit_code = api_entrypoint.run(_settings(None))

    assert exit_code == 0
    assert calls.start_calls == []
    assert calls.create_app_kwargs is not None
    assert "metrics" not in calls.create_app_kwargs
    assert calls.metrics_server.stop_calls == 0


def test_si_no_se_puede_leer_la_version_no_se_sirve_y_el_log_es_controlado(
    calls: _Calls, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _version_fails(_name: str) -> str:
        raise RuntimeError("detalle interno")

    monkeypatch.setattr(api_entrypoint.importlib.metadata, "version", _version_fails)

    with caplog.at_level(logging.ERROR):
        exit_code = api_entrypoint.run(_settings(_METRICS_PORT))

    assert exit_code == 1
    assert calls.create_app_kwargs is None
    assert calls.start_calls == []
    assert calls.server_run_calls == 0
    assert "RuntimeError" in caplog.text
    assert "detalle interno" not in caplog.text
