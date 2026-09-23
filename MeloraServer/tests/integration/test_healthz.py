"""`GET /healthz`: 200 sin cuerpo (ADR-0011 §6), sobre la app ASGI real.

Usa `httpx.ASGITransport` para hablar con la aplicación FastAPI en proceso,
sin levantar un servidor Uvicorn real (ADR-0010 §1.1 C8, `.claude/rules/testing.md`).
No toca PostgreSQL: en M1 `/healthz` no depende de la base de datos.
"""

from __future__ import annotations

import httpx

from melora.interfaces.http.app import create_app


async def test_healthz_returns_200_without_body() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.content == b""
