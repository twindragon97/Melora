"""M16 S3: `GET /api/v1/admin/status/storage` a nivel de ruta (sin base)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.admin_status import build_admin_status_router

NOW = datetime(2026, 10, 28, 9, 30, 0, tzinfo=timezone.utc)
MEDIA_ROOT = Path("/ruta/de/medios/configurada")
PATH = "/api/v1/admin/status/storage"


class FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _app(role: Role, disk_usage) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_admin_status_router(MEDIA_ROOT, disk_usage=disk_usage, now=lambda: NOW)
    )
    app.state.permission_store = FakePermissionStore(ROLE_PACKAGES[role])
    session = AuthenticatedSession(
        user_id=uuid.UUID(int=1),
        session_id=uuid.UUID(int=7),
        role=role.value,
        remember_device=False,
        access_token_expires_at=NOW + timedelta(hours=1),
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    return app


async def _get(app: FastAPI) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.get(PATH)


def test_solo_admin_y_owner_tienen_server_status_read() -> None:
    holders = {role for role, perms in ROLE_PACKAGES.items() if Permission.SERVER_STATUS_READ in perms}
    assert holders == {Role.ADMIN, Role.OWNER}


async def test_owner_y_admin_reciben_200_con_enteros_y_marca_iso() -> None:
    for role in (Role.OWNER, Role.ADMIN):
        response = await _get(_app(role, lambda path: (1000, 400, 600)))

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"free_bytes", "total_bytes", "measured_at"}
        assert body["free_bytes"] == 600 and type(body["free_bytes"]) is int
        assert body["total_bytes"] == 1000 and type(body["total_bytes"]) is int
        assert datetime.fromisoformat(body["measured_at"].replace("Z", "+00:00")) == NOW


async def test_un_usuario_normal_recibe_403() -> None:
    response = await _get(_app(Role.LISTENER, lambda path: (1000, 400, 600)))

    assert response.status_code == 403


async def test_si_falla_la_medicion_responde_503_sin_inventar_numeros() -> None:
    def failing(path: Path) -> tuple[int, int, int]:
        raise FileNotFoundError(str(path))

    response = await _get(_app(Role.ADMIN, failing))

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "storage_unavailable"
    assert "free_bytes" not in body


async def test_la_ruta_medida_es_la_configurada() -> None:
    measured: list[Path] = []

    def recording(path: Path) -> tuple[int, int, int]:
        measured.append(path)
        return (10, 5, 5)

    await _get(_app(Role.OWNER, recording))

    assert measured == [MEDIA_ROOT]
