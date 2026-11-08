"""M24a-5 S3b: `DELETE /admin/users/{id}` con un servicio doble (la lógica tiene sus propias pruebas).

La integración (borrado real, sesiones, auditoría) es una pieza aparte.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.identity.user_account_deletion import (
    ActionDenied,
    DeletionRefused,
    JournalUnavailable,
    LastOwner,
    TargetNotVisible,
    UserDeleted,
)
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.admin_user_delete import build_admin_user_delete_router
from melora.platform.errors import DatabaseUnavailableError

ACTOR_ID = uuid.UUID(int=1)
TARGET_ID = uuid.UUID(int=2)
SESSION_ID = uuid.UUID(int=99)


class _Service:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.calls: list[dict] = []

    async def delete(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _Store:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _app(
    service: _Service,
    *,
    permissions: frozenset[Permission] = ROLE_PACKAGES[Role.ADMIN],
    fresh_reauth: bool = True,
) -> FastAPI:
    app = FastAPI()
    app.include_router(build_admin_user_delete_router(service))  # type: ignore[arg-type]
    app.state.permission_store = _Store(permissions)
    now = datetime.now(timezone.utc)
    session = AuthenticatedSession(
        user_id=ACTOR_ID,
        session_id=SESSION_ID,
        role=Role.ADMIN.value,
        remember_device=False,
        access_token_expires_at=now + timedelta(hours=1),
        reauth_at=now if fresh_reauth else now - timedelta(hours=1),
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    return app


async def _delete(app: FastAPI, user_id: object = TARGET_ID) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.delete(f"/api/v1/admin/users/{user_id}")


async def test_deleted_is_204_without_body_and_passes_actor_session_and_target() -> None:
    service = _Service(UserDeleted())

    response = await _delete(_app(service))

    assert response.status_code == 204
    assert response.content == b""
    assert response.headers["cache-control"] == "no-store"
    assert service.calls == [{"actor_id": ACTOR_ID, "session_id": SESSION_ID, "target_id": TARGET_ID}]


@pytest.mark.parametrize(
    ("outcome", "status", "code"),
    [
        (TargetNotVisible(), 404, "users.not_found"),
        (ActionDenied("users.target_is_owner"), 403, "users.target_is_owner"),
        (ActionDenied("auth.permission_denied"), 403, "auth.permission_denied"),
        (LastOwner(), 409, "users.last_owner"),
        (JournalUnavailable(), 503, "journal.unavailable"),
        (DatabaseUnavailableError("caida"), 503, "unavailable"),
    ],
)
async def test_each_service_outcome_maps_to_its_http_status(outcome: object, status: int, code: str) -> None:
    response = await _delete(_app(_Service(outcome)))

    assert response.status_code == status
    assert response.json()["code"] == code
    if status == 503:
        assert response.headers["retry-after"] == "5"


async def test_a_refused_deletion_is_500_delete_failed_without_retry_after(
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = await _delete(_app(_Service(DeletionRefused("ME011"))))

    assert response.status_code == 500
    assert response.json()["code"] == "users.delete_failed"
    assert "retry-after" not in response.headers
    assert "sqlstate=ME011" in caplog.text
    assert str(TARGET_ID) not in caplog.text


async def test_a_malformed_id_is_404_without_calling_the_service() -> None:
    service = _Service(UserDeleted())

    response = await _delete(_app(service), "no-es-un-uuid")

    assert response.status_code == 404
    assert response.json()["code"] == "users.not_found"
    assert service.calls == []


async def test_without_a_recent_reauth_it_is_403_reauth_required_and_the_service_is_not_called() -> None:
    service = _Service(UserDeleted())

    response = await _delete(_app(service, fresh_reauth=False))

    assert response.status_code == 403
    assert response.json()["code"] == "auth.reauth_required"
    assert service.calls == []


async def test_without_users_delete_it_is_403_permission_denied_even_with_stale_reauth() -> None:
    service = _Service(UserDeleted())
    permissions = ROLE_PACKAGES[Role.ADMIN] - {Permission.USERS_DELETE}

    response = await _delete(_app(service, permissions=permissions, fresh_reauth=False))

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert service.calls == []
