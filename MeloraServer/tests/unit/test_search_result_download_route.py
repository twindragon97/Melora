"""`routes/search_result_download.py` (M7 S18, 1/2): las barreras, con doble.

El manejador es un doble; lo que se comprueba es el orden permiso -> cuerpo ->
limitador -> clic en vuelo -> manejador, y que cada corte ocurre sin llamarlo.
"""

from __future__ import annotations

import asyncio
import uuid
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from melora.acquisition.service import OnFailedPolicy
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.search_result_download import (
    CLICK_IN_FLIGHT_CODE,
    build_search_result_download_router,
)

_URL = "/api/v1/me/downloads/search-result"
_VIDEO_ID = "dQw4w9WgXcQ"
_USER_A = uuid.uuid4()
_USER_B = uuid.uuid4()


def _session(user_id: UUID) -> AuthenticatedSession:
    return AuthenticatedSession(
        user_id=user_id, session_id=uuid.uuid4(), role="listener", remember_device=False
    )


class _FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


class _FakeHandler:
    """Cuenta llamadas; puede esperar un evento, lanzar, o devolver 200."""

    def __init__(self) -> None:
        self.calls: list[tuple[UUID, str]] = []
        self.policies: list[OnFailedPolicy] = []
        self.gate: asyncio.Event | None = None
        self.started = asyncio.Event()
        self.error: Exception | None = None

    async def __call__(
        self,
        user_id: UUID,
        session_id: UUID,
        video_id: str,
        request_id: str | None,
        on_failed: OnFailedPolicy,
    ) -> JSONResponse:
        self.calls.append((user_id, video_id))
        self.policies.append(on_failed)
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return JSONResponse(status_code=200, content={"ok": True})


class _Harness:
    def __init__(
        self,
        *,
        permissions: frozenset[Permission] = frozenset({Permission.DOWNLOADS_REQUEST}),
        limit: int = 10,
    ) -> None:
        self.handler = _FakeHandler()
        self.current_user = _USER_A
        app = FastAPI()
        app.include_router(
            build_search_result_download_router(
                self.handler, RefreshSessionRateLimiter(limit_per_minute=limit)
            )
        )
        app.state.permission_store = _FakePermissionStore(permissions)
        self.app = app
        app.dependency_overrides[require_session] = lambda: _session(self.current_user)
        install_error_handlers(app)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://testserver",
        )

    async def click(self, video_id: str = _VIDEO_ID) -> httpx.Response:
        return await self.client.post(_URL, json={"video_id": video_id})


@pytest.mark.asyncio
async def test_without_permission_is_403_and_handler_not_called() -> None:
    harness = _Harness(permissions=frozenset())
    response = await harness.click()
    assert response.status_code == 403
    assert harness.handler.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("video_id", ["abcdefghij", "abcdefghijkl", "abcdefghij/", "abcdefghij\n"])
async def test_invalid_video_id_is_422_and_handler_not_called(video_id: str) -> None:
    harness = _Harness()
    response = await harness.click(video_id)
    assert response.status_code == 422
    assert harness.handler.calls == []


@pytest.mark.asyncio
async def test_valid_click_reaches_handler() -> None:
    harness = _Harness()
    response = await harness.click()
    assert response.status_code == 200
    assert harness.handler.calls == [(_USER_A, _VIDEO_ID)]


@pytest.mark.asyncio
async def test_eleventh_click_in_a_minute_is_rate_limited_and_other_user_unaffected() -> None:
    harness = _Harness()
    for _ in range(10):
        assert (await harness.click()).status_code == 200
    response = await harness.click()
    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert "retry-after" in response.headers
    assert len(harness.handler.calls) == 10

    harness.current_user = _USER_B
    assert (await harness.click()).status_code == 200


@pytest.mark.asyncio
async def test_forbidden_click_does_not_consume_limiter() -> None:
    forbidden = _Harness(permissions=frozenset(), limit=1)
    for _ in range(3):
        assert (await forbidden.click()).status_code == 403
    # Mismo limitador, ahora con permiso: el primer clic aún cabe.
    forbidden.app.state.permission_store = _FakePermissionStore(
        frozenset({Permission.DOWNLOADS_REQUEST})
    )
    assert (await forbidden.click()).status_code == 200


@pytest.mark.asyncio
async def test_invalid_body_does_not_consume_limiter() -> None:
    harness = _Harness(limit=1)
    for _ in range(3):
        assert (await harness.click("corto")).status_code == 422
    assert (await harness.click()).status_code == 200


async def _start_blocked_click(harness: _Harness) -> asyncio.Task[httpx.Response]:
    harness.handler.gate = asyncio.Event()
    harness.handler.started.clear()
    task = asyncio.create_task(harness.click())
    await asyncio.wait_for(harness.handler.started.wait(), timeout=2)
    return task


@pytest.mark.asyncio
async def test_second_simultaneous_click_same_user_rejected_immediately() -> None:
    harness = _Harness()
    first = await _start_blocked_click(harness)

    second = await asyncio.wait_for(harness.click(), timeout=1)
    assert second.status_code == 409
    assert second.json()["code"] == CLICK_IN_FLIGHT_CODE
    assert len(harness.handler.calls) == 1

    assert harness.handler.gate is not None
    harness.handler.gate.set()
    assert (await first).status_code == 200


@pytest.mark.asyncio
async def test_other_user_not_blocked_by_in_flight_of_first() -> None:
    harness = _Harness()
    first = await _start_blocked_click(harness)

    first_gate = harness.handler.gate
    assert first_gate is not None
    harness.current_user = _USER_B
    harness.handler.gate = None  # el doble de B no espera
    assert (await asyncio.wait_for(harness.click(), timeout=1)).status_code == 200

    first_gate.set()
    assert (await first).status_code == 200


@pytest.mark.asyncio
async def test_registry_released_after_success() -> None:
    harness = _Harness()
    assert (await harness.click()).status_code == 200
    assert (await harness.click()).status_code == 200


@pytest.mark.asyncio
async def test_registry_released_after_handler_raises() -> None:
    harness = _Harness()
    harness.handler.error = RuntimeError("proveedor caído")
    assert (await harness.click()).status_code == 500
    harness.handler.error = None
    assert (await harness.click()).status_code == 200


@pytest.mark.asyncio
async def test_registry_released_after_cancellation() -> None:
    harness = _Harness()
    first = await _start_blocked_click(harness)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    harness.handler.gate = None
    assert (await harness.click()).status_code == 200


@pytest.mark.asyncio
async def test_without_on_failed_handler_gets_skip() -> None:
    harness = _Harness()
    assert (await harness.click()).status_code == 200
    assert harness.handler.policies == [OnFailedPolicy.SKIP]


@pytest.mark.asyncio
async def test_on_failed_retry_reaches_handler() -> None:
    harness = _Harness()
    response = await harness.client.post(_URL, json={"video_id": _VIDEO_ID, "on_failed": "retry"})
    assert response.status_code == 200
    assert harness.handler.policies == [OnFailedPolicy.RETRY]


@pytest.mark.asyncio
async def test_unknown_on_failed_is_422_and_handler_not_called() -> None:
    harness = _Harness()
    response = await harness.client.post(_URL, json={"video_id": _VIDEO_ID, "on_failed": "bogus"})
    assert response.status_code == 422
    assert harness.handler.calls == []
