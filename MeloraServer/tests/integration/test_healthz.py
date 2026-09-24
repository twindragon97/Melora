"""`GET /healthz`: 200 sin cuerpo (ADR-0011 §6), sobre la app ASGI real.

Usa `httpx.ASGITransport` para hablar con la aplicación FastAPI en proceso,
sin levantar un servidor Uvicorn real (ADR-0010 §1.1 C8, `.claude/rules/testing.md`).
No toca PostgreSQL: en M1 `/healthz` no depende de la base de datos.
"""

from __future__ import annotations

import httpx

from melora.interfaces.http.app import create_app
from melora.interfaces.http.rate_limit import RATE_LIMIT_LIMIT_HEADER, RETRY_AFTER_HEADER


def _client(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_healthz_returns_200_without_body() -> None:
    app = create_app()
    async with _client(app) as client:
        response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.content == b""


async def test_healthz_is_rate_limited_at_60_per_minute_per_ip() -> None:
    """ADR-0011 §6 (heredada de ADR-0006 §11): mismo límite que el handshake.

    El `HEALTHCHECK` del `Dockerfile` sondea cada 10 s (6/min), muy por
    debajo de este límite; ver el comentario de `interfaces/http/app.py`.
    """
    app = create_app()

    async with _client(app) as client:
        for _ in range(60):
            allowed = await client.get("/healthz")
            assert allowed.status_code == 200
            assert allowed.headers[RATE_LIMIT_LIMIT_HEADER] == "60"

        blocked = await client.get("/healthz")

    assert blocked.status_code == 429
    assert blocked.headers["content-type"].startswith("application/problem+json")
    assert blocked.json()["code"] == "rate_limited"
    assert RETRY_AFTER_HEADER in blocked.headers
