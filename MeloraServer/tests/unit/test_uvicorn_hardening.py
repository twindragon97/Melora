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

No se puede invocar `uvicorn.run` de verdad en una prueba (abre un socket y
bloquea), así que se sustituye por un doble que captura los argumentos con
los que se le llamó; `_prepare` también se sustituye para no depender de
PostgreSQL.
"""

from __future__ import annotations

from typing import Any

import pytest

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


def test_uvicorn_runs_with_proxy_headers_and_server_header_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_kwargs: dict[str, Any] = {}

    def _fake_uvicorn_run(*_args: object, **kwargs: object) -> None:
        captured_kwargs.update(kwargs)

    monkeypatch.setattr(api_entrypoint, "_prepare", _fake_prepare_skips_the_database)
    monkeypatch.setattr(api_entrypoint.uvicorn, "run", _fake_uvicorn_run)

    exit_code = api_entrypoint.run(_settings())

    assert exit_code == 0
    assert captured_kwargs["proxy_headers"] is False
    assert captured_kwargs["server_header"] is False


def test_el_log_de_acceso_de_uvicorn_redacta_el_ticket_de_medios(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El MediaTicket va en la URL y Uvicorn registra la ruta con su query."""
    captured_kwargs: dict[str, Any] = {}

    def _fake_uvicorn_run(*_args: object, **kwargs: object) -> None:
        captured_kwargs.update(kwargs)

    monkeypatch.setattr(api_entrypoint, "_prepare", _fake_prepare_skips_the_database)
    monkeypatch.setattr(api_entrypoint.uvicorn, "run", _fake_uvicorn_run)

    api_entrypoint.run(_settings())

    log_config = captured_kwargs["log_config"]
    attached = log_config["handlers"]["access"]["filters"]
    assert attached
    for name in attached:
        assert log_config["filters"][name]["()"] is MediaTicketRedactionFilter
