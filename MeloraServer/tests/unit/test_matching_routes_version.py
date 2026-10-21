"""`version` en la raíz de las respuestas de acción de `routes/matching.py`
(M19 S4), sin base real: servicio doble. La integración está en
`tests/integration/test_matching_routes.py`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import httpx
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.matching import build_matching_router
from melora.matching.models import ResolutionState
from melora.matching.service import (
    ChoiceOutcome,
    RequestedResolution,
    ResolutionNotFoundError,
)
from melora.platform.errors import DatabaseUnavailableError

_USER_ID = uuid.uuid4()
_RESOLUTION_ID = uuid.uuid4()
_TRACK_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_VERSION = 44


class _FakePermissionStore:
    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(
            permissions=frozenset({Permission.DOWNLOADS_REQUEST}), version=1
        )


@dataclass
class _FakeService:
    requested: RequestedResolution | None = None
    choice: ChoiceOutcome | Exception = ChoiceOutcome.CONFIRMED
    version_error: Exception | None = None

    async def request(self, **kwargs: object) -> RequestedResolution:
        assert self.requested is not None
        return self.requested

    async def choose(self, **kwargs: object) -> ChoiceOutcome:
        if isinstance(self.choice, Exception):
            raise self.choice
        return self.choice

    async def read_download_version(self, *, user_id: uuid.UUID) -> int:
        if self.version_error is not None:
            raise self.version_error
        return _VERSION


def _client(service: _FakeService) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        build_matching_router(
            service,  # type: ignore[arg-type]
            RefreshSessionRateLimiter(limit_per_minute=100),
        )
    )
    app.state.permission_store = _FakePermissionStore()
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def _requested(*, already_open: bool = False) -> RequestedResolution:
    return RequestedResolution(
        resolution_id=_RESOLUTION_ID,
        state=ResolutionState.NEEDS_CHOICE,
        already_open=already_open,
    )


async def test_elegir_pick_lleva_la_version_de_la_lectura_posterior() -> None:
    async with _client(_FakeService()) as client:
        response = await client.post(
            f"/api/v1/resolutions/{_RESOLUTION_ID}/choice", json={"video_id": "dQw4w9WgXcQ"}
        )
    assert response.status_code == 200
    assert response.json() == {
        "version": _VERSION,
        "id": str(_RESOLUTION_ID),
        "state": ResolutionState.RESOLVED_MANUAL.value,
        "identity_confirmed": True,
    }


async def test_elegir_ninguna_tambien_lleva_version() -> None:
    service = _FakeService(choice=ChoiceOutcome.DISMISSED)
    async with _client(service) as client:
        response = await client.post(f"/api/v1/resolutions/{_RESOLUTION_ID}/choice", json={})
    assert response.status_code == 200
    assert response.json()["version"] == _VERSION


async def test_elegir_inexistente_404_sin_version() -> None:
    service = _FakeService(choice=ResolutionNotFoundError("no"))
    async with _client(service) as client:
        response = await client.post(
            f"/api/v1/resolutions/{_RESOLUTION_ID}/choice", json={"video_id": "dQw4w9WgXcQ"}
        )
    assert response.status_code == 404
    assert "version" not in response.json()


async def test_elegir_con_base_caida_al_leer_la_version_503() -> None:
    service = _FakeService(version_error=DatabaseUnavailableError("down"))
    async with _client(service) as client:
        response = await client.post(
            f"/api/v1/resolutions/{_RESOLUTION_ID}/choice", json={"video_id": "dQw4w9WgXcQ"}
        )
    assert response.status_code == 503


async def test_pedir_identificacion_creada_201_con_version() -> None:
    service = _FakeService(requested=_requested())
    async with _client(service) as client:
        response = await client.post(f"/api/v1/tracks/{_TRACK_ID}/resolution")
    assert response.status_code == 201
    assert response.json() == {
        "version": _VERSION,
        "id": str(_RESOLUTION_ID),
        "state": ResolutionState.NEEDS_CHOICE.value,
        "needs_your_pick": True,
    }


async def test_pedir_identificacion_ya_abierta_200_con_version() -> None:
    service = _FakeService(requested=_requested(already_open=True))
    async with _client(service) as client:
        response = await client.post(f"/api/v1/tracks/{_TRACK_ID}/resolution")
    assert response.status_code == 200
    assert response.json()["version"] == _VERSION
