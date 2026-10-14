"""H3: un cuerpo enorme sin sesión es 413, no 401 tras leerlo entero."""

from __future__ import annotations

import httpx

from melora.interfaces.http.app import create_app


async def test_one_megabyte_body_without_session_is_413_not_401() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/me/recent-searches",
            content=b'{"query":"' + b"a" * (1024 * 1024) + b'"}',
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 413
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "request.body_too_large"
    assert response.json()["request_id"]
