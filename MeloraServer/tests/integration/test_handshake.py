"""`GET /api/v1/server`: contrato del handshake público (ADR-0011 §5 y §6, D-23).

Sobre la app ASGI real (`httpx.ASGITransport`), sin Uvicorn ni PostgreSQL: el
handshake no depende de la base de datos (`platform/config.py:load_handshake_settings`).
"""

from __future__ import annotations

import httpx
import pytest

from melora.interfaces.http.app import create_app
from melora.interfaces.http.rate_limit import (
    RATE_LIMIT_LIMIT_HEADER,
    RATE_LIMIT_REMAINING_HEADER,
    RATE_LIMIT_RESET_HEADER,
    RETRY_AFTER_HEADER,
)
from melora.interfaces.http.response_headers import REQUEST_ID_HEADER

_MANDATORY_FIELDS = {
    "product_id",
    "api_version",
    "minimum_client_version",
    "authentication_required",
    "server_features",
    "artwork_profiles",
}


def _client(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


def _clear_handshake_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MELORA_SERVER_NAME", raising=False)
    monkeypatch.delenv("MELORA_MINIMUM_CLIENT_VERSION", raising=False)


async def test_handshake_returns_exactly_the_mandatory_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_handshake_env(monkeypatch)
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/server")

    assert response.status_code == 200
    assert response.json() == {
        "product_id": "melora",
        "api_version": "v1",
        "minimum_client_version": "0.1.0",
        "authentication_required": True,
        "server_features": [],
        "artwork_profiles": [
            {"name": "p1", "max_px": 192},
            {"name": "p2", "max_px": 320},
            {"name": "p3", "max_px": 480},
            {"name": "p4", "max_px": 720},
            {"name": "p5", "max_px": 1200},
        ],
    }


async def test_response_contains_no_statistics_or_catalog_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-23: la superficie pública no revela contenido ni actividad."""
    _clear_handshake_env(monkeypatch)
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/server")

    assert set(response.json().keys()) == _MANDATORY_FIELDS
    assert "supported_api_versions" not in response.json()


async def test_server_name_is_present_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MELORA_SERVER_NAME", "El servidor de Joel")
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/server")

    body = response.json()
    assert body["server_name"] == "El servidor de Joel"
    assert set(body.keys()) == _MANDATORY_FIELDS | {"server_name"}


async def test_server_name_key_is_absent_when_not_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_handshake_env(monkeypatch)
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/server")

    assert "server_name" not in response.json()


async def test_minimum_client_version_reflects_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_MINIMUM_CLIENT_VERSION", "1.4.2")
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/server")

    assert response.json()["minimum_client_version"] == "1.4.2"


async def test_cache_control_private_is_set_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_handshake_env(monkeypatch)
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/server")

    assert response.headers.get("Cache-Control") == "private"


async def test_request_id_header_is_always_present(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_handshake_env(monkeypatch)
    app = create_app()

    async with _client(app) as client:
        response = await client.get("/api/v1/server")

    assert response.headers.get(REQUEST_ID_HEADER)


async def test_request_id_is_always_generated_by_the_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A5: el servidor nunca deja que el llamante elija el `X-Request-Id`
    que correlaciona sus peticiones con el log -- si lo hiciera, un anónimo
    podría repetir el mismo valor en miles de peticiones distintas y el log
    dejaría de atribuir unívocamente. Antes de A5, este valor se reflejaba
    tal cual en la respuesta.
    """
    _clear_handshake_env(monkeypatch)
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/server", headers={REQUEST_ID_HEADER: "test-correlation-id-123"}
        )

    assert response.headers[REQUEST_ID_HEADER] != "test-correlation-id-123"


async def test_request_id_is_stable_shape_regardless_of_caller_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dos peticiones con el mismo `X-Request-Id` entrante deben obtener
    identificadores distintos: el servidor genera uno por petición, no lo
    memoriza por el valor entrante.
    """
    _clear_handshake_env(monkeypatch)
    app = create_app()

    async with _client(app) as client:
        first = await client.get(
            "/api/v1/server", headers={REQUEST_ID_HEADER: "repeated-value"}
        )
        second = await client.get(
            "/api/v1/server", headers={REQUEST_ID_HEADER: "repeated-value"}
        )

    assert first.headers[REQUEST_ID_HEADER] != second.headers[REQUEST_ID_HEADER]


async def test_rate_limit_blocks_the_61st_request_within_a_minute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_handshake_env(monkeypatch)
    app = create_app()

    async with _client(app) as client:
        for _ in range(60):
            allowed = await client.get("/api/v1/server")
            assert allowed.status_code == 200
            assert allowed.headers[RATE_LIMIT_LIMIT_HEADER] == "60"

        blocked = await client.get("/api/v1/server")

    assert blocked.status_code == 429
    assert blocked.headers["content-type"].startswith("application/problem+json")
    assert blocked.json()["code"] == "rate_limited"
    assert RETRY_AFTER_HEADER in blocked.headers
    assert blocked.headers[RATE_LIMIT_REMAINING_HEADER] == "0"
    assert RATE_LIMIT_RESET_HEADER in blocked.headers
    # A4: RateLimitMiddleware queda dentro de la pila de middlewares de
    # usuario, así que las cabeceras base también deben llegar en el 429.
    assert blocked.headers.get(REQUEST_ID_HEADER)
    assert blocked.headers.get("Cache-Control") == "private"
    # A8: `retry_after_s` es parte fija de la forma de ADR-0011 §2 y el 429
    # es su caso natural.
    assert blocked.json()["retry_after_s"] == int(blocked.headers[RETRY_AFTER_HEADER])
