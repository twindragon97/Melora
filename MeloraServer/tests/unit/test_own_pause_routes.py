"""`routes/own_pause.py` (M15 S7a2), sin base real: traducción HTTP del servicio."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

import httpx
from fastapi import APIRouter, FastAPI

from melora.acquisition.own_pause import PauseResult
from melora.acquisition.queue_rotation import RotationResult
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.own_pause import build_own_pause_router
from melora.interfaces.http.routes.queue_rotation import build_queue_rotation_router
from melora.platform.errors import DatabaseUnavailableError

_USER_ID = uuid.uuid4()
_JOB_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PAUSE_URL = "/api/v1/me/downloads/pause"
_RESUME_URL = "/api/v1/me/downloads/resume"
_ROW_URL = f"/api/v1/me/downloads/{_JOB_ID}/rotate"


class _FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


@dataclass
class _FakePauseService:
    error: Exception | None = None
    wrote: bool = True
    calls: list[tuple[str, UUID]] = field(default_factory=list)

    async def pause(self, *, user_id: UUID) -> PauseResult:
        self.calls.append(("pause", user_id))
        if self.error:
            raise self.error
        return PauseResult(paused_by_you=True, version=7, wrote=self.wrote)

    async def resume(self, *, user_id: UUID) -> PauseResult:
        self.calls.append(("resume", user_id))
        if self.error:
            raise self.error
        return PauseResult(paused_by_you=False, version=8, wrote=self.wrote)


class _FakeRotationService:
    async def rotate_download_row(self, **kwargs: object) -> RotationResult:
        return RotationResult(revision=1, version=1, wrote=True)


def _app(
    service: _FakePauseService,
    *,
    limiter: RefreshSessionRateLimiter | None = None,
    permissions: frozenset[Permission] = frozenset({Permission.DOWNLOADS_MANAGE_OWN}),
    on_resumed: Callable[[], None] | None = None,
) -> FastAPI:
    shared_limiter = limiter or RefreshSessionRateLimiter(limit_per_minute=100)
    app = FastAPI()
    # `GET /me/downloads/{job_id}` declarada ANTES, como en el router real de
    # descargas: `pause`/`resume` (POST) no deben acabar capturadas por ella.
    capture = APIRouter()

    @capture.get("/api/v1/me/downloads/{job_id}")
    async def capture_get(job_id: str) -> dict[str, str]:
        return {"captured": job_id}

    app.include_router(capture)
    app.include_router(build_own_pause_router(service, shared_limiter, on_resumed))  # type: ignore[arg-type]
    app.include_router(
        build_queue_rotation_router(_FakeRotationService(), shared_limiter)  # type: ignore[arg-type]
    )
    app.state.permission_store = _FakePermissionStore(permissions)
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_pausar_200_con_paused_by_you_true_y_sin_wrote() -> None:
    service = _FakePauseService()
    async with _client(_app(service)) as client:
        response = await client.post(_PAUSE_URL)
    assert response.status_code == 200
    assert response.json() == {"paused_by_you": True, "version": 7}
    assert service.calls == [("pause", _USER_ID)]


async def test_reanudar_200_con_paused_by_you_false_y_sin_wrote() -> None:
    service = _FakePauseService()
    async with _client(_app(service)) as client:
        response = await client.post(_RESUME_URL)
    assert response.status_code == 200
    assert response.json() == {"paused_by_you": False, "version": 8}
    assert service.calls == [("resume", _USER_ID)]


async def test_pause_y_resume_no_las_captura_una_ruta_con_parametro() -> None:
    service = _FakePauseService()
    async with _client(_app(service)) as client:
        pause = await client.post(_PAUSE_URL)
        resume = await client.post(_RESUME_URL)
    assert "captured" not in pause.json()
    assert "captured" not in resume.json()
    assert [name for name, _ in service.calls] == ["pause", "resume"]


async def test_sin_downloads_manage_own_403_y_no_llama_al_servicio() -> None:
    service = _FakePauseService()
    app = _app(service, permissions=frozenset({Permission.DOWNLOADS_REQUEST}))
    async with _client(app) as client:
        pause = await client.post(_PAUSE_URL)
        resume = await client.post(_RESUME_URL)
    assert (pause.status_code, resume.status_code) == (403, 403)
    assert service.calls == []


async def test_base_de_datos_caida_503_con_retry_after() -> None:
    service = _FakePauseService(error=DatabaseUnavailableError("down"))
    async with _client(_app(service)) as client:
        pause = await client.post(_PAUSE_URL)
        resume = await client.post(_RESUME_URL)
    for response in (pause, resume):
        assert response.status_code == 503
        assert response.headers["retry-after"] == "5"


async def test_el_limitador_es_compartido_con_las_rutas_de_rotacion() -> None:
    service = _FakePauseService()
    limiter = RefreshSessionRateLimiter(limit_per_minute=2)
    async with _client(_app(service, limiter=limiter)) as client:
        rotate = await client.post(_ROW_URL)
        pause = await client.post(_PAUSE_URL)
        third = await client.post(_RESUME_URL)
    assert (rotate.status_code, pause.status_code) == (200, 200)
    assert third.status_code == 429
    assert third.json()["code"] == "rate_limited"
    assert int(third.headers["retry-after"]) >= 1
    assert service.calls == [("pause", _USER_ID)]


async def test_reanudar_que_escribio_despierta_al_drenador() -> None:
    wakes: list[None] = []
    async with _client(_app(_FakePauseService(wrote=True), on_resumed=lambda: wakes.append(None))) as client:
        response = await client.post(_RESUME_URL)
    assert response.status_code == 200
    assert len(wakes) == 1


async def test_reanudar_sin_escribir_no_despierta_al_drenador() -> None:
    wakes: list[None] = []
    async with _client(_app(_FakePauseService(wrote=False), on_resumed=lambda: wakes.append(None))) as client:
        response = await client.post(_RESUME_URL)
    assert response.status_code == 200
    assert wakes == []


async def test_pausar_no_despierta_al_drenador() -> None:
    wakes: list[None] = []
    async with _client(_app(_FakePauseService(wrote=True), on_resumed=lambda: wakes.append(None))) as client:
        await client.post(_PAUSE_URL)
    assert wakes == []
