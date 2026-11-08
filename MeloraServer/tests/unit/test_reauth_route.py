"""`POST /api/v1/auth/reauth`: contraseña errónea es 403, nunca 401 (convención M24a §0.3).

Un `401` que no sea de token hace que el `SessionInterceptor` del cliente dé la
sesión por muerta y la cierre; reautenticarse mal no debe desconectar a nadie.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx
from fastapi import FastAPI

from melora.identity.reauth import Reauthenticated, ReauthRejected
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.reauth import build_reauth_router

_PATH = "/api/v1/auth/reauth"
_SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)


class _Service:
    def __init__(self, result: object) -> None:
        self._result = result

    async def reauthenticate(self, **_: object) -> object:
        return self._result


def _client(result: object) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        build_reauth_router(
            _Service(result),  # type: ignore[arg-type]
            RefreshSessionRateLimiter(limit_per_minute=100),
        )
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_wrong_password_is_403_invalid_current_password_never_401() -> None:
    async with _client(ReauthRejected()) as http:
        response = await http.post(_PATH, json={"password": "nope-nope"})

    assert response.status_code == 403
    assert response.json()["code"] == "auth.invalid_current_password"
    assert response.headers["Cache-Control"] == "no-store"
    assert "nope-nope" not in response.text


async def test_right_password_is_200() -> None:
    result = Reauthenticated(reauthenticated_at=datetime.now(UTC))
    async with _client(result) as http:
        response = await http.post(_PATH, json={"password": "whatever"})

    assert response.status_code == 200
