"""M24b S2b: `GET /api/v1/admin/status/lastfm-cache` a nivel de ruta (sin base)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.admin_lastfm_cache import build_admin_lastfm_cache_router
from melora.lastfm.cache_budget import (
    CHARTS_QUOTA_BYTES,
    EVICTION_THRESHOLD_BYTES,
    GRAPH_QUOTA_BYTES,
    QUOTA_BYTES,
)
from melora.lastfm.cache_usage_reader import CacheUsageReading

NOW = datetime(2026, 11, 12, 9, 30, 0, tzinfo=timezone.utc)
PATH = "/api/v1/admin/status/lastfm-cache"
KEYS = {
    "lastfm_configured",
    "measured_at",
    "total_bytes",
    "eviction_threshold_bytes",
    "quota_bytes",
    "shared",
    "private_bytes",
}


class FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _app(role: Role, reading: CacheUsageReading | Exception, configured: bool = True, session: bool = True) -> FastAPI:
    async def read_usage() -> CacheUsageReading:
        if isinstance(reading, Exception):
            raise reading
        return reading

    app = FastAPI()
    app.include_router(build_admin_lastfm_cache_router(read_usage, lambda: configured))
    app.state.permission_store = FakePermissionStore(ROLE_PACKAGES[role])
    if session:
        authenticated = AuthenticatedSession(
            user_id=uuid.UUID(int=1),
            session_id=uuid.UUID(int=7),
            role=role.value,
            remember_device=False,
            access_token_expires_at=NOW + timedelta(hours=1),
        )
        app.dependency_overrides[require_session] = lambda: authenticated
    install_error_handlers(app)
    app.add_middleware(ResponseHeadersMiddleware)
    return app


async def _get(app: FastAPI) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.get(PATH)


def _reading(**by_category: int) -> CacheUsageReading:
    return CacheUsageReading(by_category=by_category, measured_at=NOW)


async def test_forma_exacta_de_claves_y_topes_de_cache_budget() -> None:
    response = await _get(_app(Role.ADMIN, _reading(graph=10, charts=20, loved=1, profile=2)))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == KEYS
    assert body["lastfm_configured"] is True
    assert datetime.fromisoformat(body["measured_at"].replace("Z", "+00:00")) == NOW
    assert body["eviction_threshold_bytes"] == EVICTION_THRESHOLD_BYTES
    assert body["quota_bytes"] == QUOTA_BYTES
    assert body["total_bytes"] == 33
    assert body["shared"] == [
        {"category": "graph", "bytes": 10, "quota_bytes": GRAPH_QUOTA_BYTES, "frozen": False},
        {"category": "charts", "bytes": 20, "quota_bytes": CHARTS_QUOTA_BYTES, "frozen": False},
    ]


async def test_loved_y_profile_van_sumados_y_nunca_por_separado() -> None:
    response = await _get(_app(Role.OWNER, _reading(graph=10, charts=20, loved=1000, profile=300)))

    body = response.json()
    assert body["private_bytes"] == 1300
    text = response.text.lower()
    assert "loved" not in text
    assert "profile" not in text
    assert {entry["category"] for entry in body["shared"]} == {"graph", "charts"}


async def test_tabla_vacia_da_measured_at_null_y_ceros() -> None:
    response = await _get(_app(Role.OWNER, CacheUsageReading(by_category={}, measured_at=None)))

    assert response.status_code == 200
    body = response.json()
    assert body["measured_at"] is None
    assert body["total_bytes"] == 0
    assert body["private_bytes"] == 0
    assert [(e["bytes"], e["frozen"]) for e in body["shared"]] == [(0, False), (0, False)]


async def test_una_categoria_sobre_su_cuota_sale_congelada() -> None:
    response = await _get(_app(Role.OWNER, _reading(graph=GRAPH_QUOTA_BYTES, charts=1)))

    frozen = {entry["category"]: entry["frozen"] for entry in response.json()["shared"]}
    assert frozen == {"graph": True, "charts": False}


async def test_un_oyente_recibe_403() -> None:
    response = await _get(_app(Role.LISTENER, _reading(graph=1)))

    assert response.status_code == 403


async def test_sin_sesion_recibe_401() -> None:
    response = await _get(_app(Role.ADMIN, _reading(graph=1), session=False))

    assert response.status_code == 401


async def test_el_200_y_el_403_van_no_store() -> None:
    ok = await _get(_app(Role.ADMIN, _reading(graph=1)))
    denied = await _get(_app(Role.LISTENER, _reading(graph=1)))

    assert (ok.status_code, denied.status_code) == (200, 403)
    assert ok.headers["cache-control"] == "no-store"
    assert denied.headers["cache-control"] == "no-store"


async def test_base_caida_responde_503() -> None:
    response = await _get(_app(Role.ADMIN, OperationalError("x", {}, Exception("down"))))

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    assert "total_bytes" not in response.json()


async def test_lastfm_configured_es_falso_sin_credenciales() -> None:
    response = await _get(_app(Role.ADMIN, _reading(graph=1), configured=False))

    assert response.json()["lastfm_configured"] is False
