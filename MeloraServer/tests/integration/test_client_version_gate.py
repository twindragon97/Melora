"""`426 client.too_old` (ADR-0011 §5): puerta de versión mínima de cliente.

En M2 no existe ninguna ruta real distinta del handshake y el liveness, así
que la puerta se ejercita contra una ruta montada **solo en este módulo de
pruebas** (`docs/specifications/m2-handshake.md` §2.5): montarla después de
`create_app()` no la exime de los middlewares, que envuelven el ASGI app
completo y no dependen de en qué momento se registró la ruta.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import APIRouter

from melora.interfaces.http.app import create_app

_PROBE_PATH = "/api/v1/_test/gate-probe"


def _mount_probe_route(app: object) -> None:
    router = APIRouter()

    @router.get(_PROBE_PATH)
    async def _probe() -> dict[str, bool]:  # pragma: no cover - solo se invoca si la puerta deja pasar
        return {"ok": True}

    app.include_router(router)


def _client(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_client_below_minimum_version_gets_426_on_a_non_exempt_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_MINIMUM_CLIENT_VERSION", "1.0.0")
    app = create_app()
    _mount_probe_route(app)

    async with _client(app) as client:
        response = await client.get(
            _PROBE_PATH, headers={"X-Melora-Client": "melora-flutter/0.9.0 (android)"}
        )

    assert response.status_code == 426
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "client.too_old"
    assert body["minimum_client_version"] == "1.0.0"


async def test_client_below_minimum_version_can_still_read_the_handshake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_MINIMUM_CLIENT_VERSION", "1.0.0")
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/api/v1/server", headers={"X-Melora-Client": "melora-flutter/0.9.0 (android)"}
        )

    assert response.status_code == 200


async def test_client_below_minimum_version_can_still_reach_liveness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_MINIMUM_CLIENT_VERSION", "1.0.0")
    app = create_app()

    async with _client(app) as client:
        response = await client.get(
            "/healthz", headers={"X-Melora-Client": "melora-flutter/0.9.0 (android)"}
        )

    assert response.status_code == 200


async def test_client_exactly_at_the_minimum_version_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_MINIMUM_CLIENT_VERSION", "1.0.0")
    app = create_app()
    _mount_probe_route(app)

    async with _client(app) as client:
        response = await client.get(
            _PROBE_PATH, headers={"X-Melora-Client": "melora-flutter/1.0.0 (ios)"}
        )

    assert response.status_code == 200


async def test_client_above_the_minimum_version_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_MINIMUM_CLIENT_VERSION", "1.0.0")
    app = create_app()
    _mount_probe_route(app)

    async with _client(app) as client:
        response = await client.get(
            _PROBE_PATH, headers={"X-Melora-Client": "melora-flutter/1.5.2 (ios)"}
        )

    assert response.status_code == 200


async def test_missing_client_header_is_served_without_compatibility_concession(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_MINIMUM_CLIENT_VERSION", "1.0.0")
    app = create_app()
    _mount_probe_route(app)

    async with _client(app) as client:
        response = await client.get(_PROBE_PATH)

    assert response.status_code == 200


async def test_unreadable_client_header_is_served_without_compatibility_concession(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MELORA_MINIMUM_CLIENT_VERSION", "1.0.0")
    app = create_app()
    _mount_probe_route(app)

    async with _client(app) as client:
        response = await client.get(
            _PROBE_PATH, headers={"X-Melora-Client": "not-the-expected-shape"}
        )

    assert response.status_code == 200
