"""M24c-1a R2 (B1): `no-store` por prefijo en toda respuesta, error incluido.

Una app minima con el middleware y los manejadores reales; las rutas lanzan cada error.
Bajo `/api/v1/admin/downloads/` todo es `no-store`; fuera, `private` como siempre.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI, Response

from melora.identity.permissions import Permission
from melora.interfaces.http.authentication import (
    SessionAuthenticationError,
    SessionValidationUnavailableError,
)
from melora.interfaces.http.authorization import (
    PermissionCheckUnavailableError,
    PermissionDeniedError,
)
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware

PREFIX = "/api/v1/admin/downloads"
OTHER = "/api/v1/other"


def _app() -> FastAPI:
    app = FastAPI()

    def add_failures(base: str) -> None:
        @app.get(f"{base}/ok")
        async def ok() -> dict[str, bool]:
            return {"ok": True}

        @app.get(f"{base}/401")
        async def unauthenticated() -> None:
            raise SessionAuthenticationError("auth.token_missing")

        @app.get(f"{base}/403")
        async def denied() -> None:
            raise PermissionDeniedError(Permission.DOWNLOADS_QUEUE_READ)

        @app.get(f"{base}/422")
        async def invalid(number: int) -> None:
            return None

        @app.get(f"{base}/500")
        async def broken() -> None:
            raise RuntimeError("boom")

        @app.get(f"{base}/503-permission")
        async def permission_unavailable() -> None:
            raise PermissionCheckUnavailableError()

        @app.get(f"{base}/503-session")
        async def session_unavailable() -> None:
            raise SessionValidationUnavailableError()

    @app.get(f"{PREFIX}/public")
    async def public_under_prefix() -> Response:
        return Response("x", headers={"Cache-Control": "public, max-age=60"})

    @app.get(f"{OTHER}/own-no-store")
    async def own_no_store_outside_prefix() -> Response:
        return Response("x", headers={"Cache-Control": "no-store"})

    add_failures(PREFIX)
    add_failures(OTHER)
    install_error_handlers(app)
    app.add_middleware(ResponseHeadersMiddleware)
    return app


async def _get(path: str) -> httpx.Response:
    # `raise_app_exceptions=False`: el 500 lo construye el manejador, no se relanza.
    transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.get(path)


CASES = [
    ("/ok", 200),
    ("/401", 401),
    ("/403", 403),
    ("/422", 422),
    ("/500", 500),
    ("/503-permission", 503),
    ("/503-session", 503),
    ("/does-not-exist", 404),
]


@pytest.mark.parametrize(("suffix", "status"), CASES)
async def test_under_the_prefix_every_response_is_no_store(suffix: str, status: int) -> None:
    response = await _get(PREFIX + suffix)

    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"


async def test_a_method_not_allowed_under_the_prefix_is_no_store() -> None:
    transport = httpx.ASGITransport(app=_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        response = await client.post(PREFIX + "/ok")

    assert response.status_code == 405
    assert response.headers["cache-control"] == "no-store"


async def test_under_the_prefix_a_route_cache_control_is_overwritten_with_no_store() -> None:
    response = await _get(PREFIX + "/public")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


async def test_outside_the_prefix_a_route_cache_control_is_preserved() -> None:
    response = await _get(OTHER + "/own-no-store")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(("suffix", "status"), CASES)
async def test_outside_the_prefix_responses_stay_private(suffix: str, status: int) -> None:
    path = OTHER + suffix if suffix != "/does-not-exist" else "/nowhere"
    response = await _get(path)

    assert response.status_code == status
    assert response.headers["cache-control"] == "private"
