"""M24a-6 S1b: `POST /admin/users/{id}/owner-transfer` con servicios dobles (la lógica tiene sus pruebas).

La integración (traspaso real, sesiones, auditoría) es una pieza aparte.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.owner_transfer import (
    JournalUnavailable,
    NotOwner,
    OwnerTransferred,
    TargetIsSelf,
    TargetNotActiveAdmin,
    TargetNotFound,
)
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.reauth import Reauthenticated, ReauthRejected
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.admin_owner_transfer import build_admin_owner_transfer_router
from melora.platform.errors import DatabaseUnavailableError

ACTOR_ID = uuid.UUID(int=1)
TARGET_ID = uuid.UUID(int=2)
SESSION_ID = uuid.UUID(int=99)


class _Service:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.calls: list[dict] = []

    async def transfer(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _Reauth:
    def __init__(self, *, password_ok: bool = True) -> None:
        self.password_ok = password_ok
        self.calls: list[dict] = []

    async def reauthenticate(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if self.password_ok:
            return Reauthenticated(reauthenticated_at=datetime.now(timezone.utc))
        return ReauthRejected()


class _Store:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _app(
    service: _Service,
    reauth: _Reauth | None = None,
    *,
    permissions: frozenset[Permission] = ROLE_PACKAGES[Role.OWNER],
    limiter: RefreshSessionRateLimiter | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_admin_owner_transfer_router(
            service,  # type: ignore[arg-type]
            reauth or _Reauth(),  # type: ignore[arg-type]
            limiter or RefreshSessionRateLimiter(limit_per_minute=5),
        )
    )
    app.state.permission_store = _Store(permissions)
    now = datetime.now(timezone.utc)
    # `reauth_at` viejo a propósito: la ruta no exige reauth reciente, la contraseña del cuerpo es la reauth.
    session = AuthenticatedSession(
        user_id=ACTOR_ID,
        session_id=SESSION_ID,
        role=Role.OWNER.value,
        remember_device=False,
        access_token_expires_at=now + timedelta(hours=1),
        reauth_at=now - timedelta(hours=1),
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    return app


async def _post(app: FastAPI, user_id: object = TARGET_ID, body: object = None) -> httpx.Response:
    payload = {"current_password": "correcta"} if body is None else body
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.post(f"/api/v1/admin/users/{user_id}/owner-transfer", json=payload)


async def test_transferred_is_204_no_store_and_passes_actor_session_and_target() -> None:
    service, reauth = _Service(OwnerTransferred()), _Reauth()

    response = await _post(_app(service, reauth))

    assert response.status_code == 204
    assert response.content == b""
    assert response.headers["cache-control"] == "no-store"
    assert service.calls == [{"actor_id": ACTOR_ID, "session_id": SESSION_ID, "target_id": TARGET_ID}]
    assert reauth.calls == [{"user_id": ACTOR_ID, "session_id": SESSION_ID, "password": "correcta"}]


@pytest.mark.parametrize(
    ("outcome", "status", "code"),
    [
        (NotOwner(), 403, "auth.permission_denied"),
        (TargetNotFound(), 404, "users.not_found"),
        (TargetNotActiveAdmin(), 409, "users.target_not_active_admin"),
        (TargetIsSelf(), 409, "users.target_is_self"),
        (JournalUnavailable(), 503, "journal.unavailable"),
        (DatabaseUnavailableError("caida"), 503, "unavailable"),
    ],
)
async def test_each_service_outcome_maps_to_its_http_status(outcome: object, status: int, code: str) -> None:
    response = await _post(_app(_Service(outcome)))

    assert response.status_code == status
    assert response.json()["code"] == code
    assert response.headers["cache-control"] == "no-store"
    if status == 503:
        assert response.headers["retry-after"] == "5"


async def test_a_wrong_password_is_403_and_the_service_is_never_called() -> None:
    service = _Service(OwnerTransferred())

    response = await _post(_app(service, _Reauth(password_ok=False)))

    assert response.status_code == 403
    assert response.json()["code"] == "auth.invalid_current_password"
    assert response.headers["cache-control"] == "no-store"
    assert service.calls == []


async def test_the_database_down_while_verifying_the_password_is_503_unavailable() -> None:
    class _DownReauth(_Reauth):
        async def reauthenticate(self, **kwargs: object) -> object:
            raise DatabaseUnavailableError("caida")

    service = _Service(OwnerTransferred())

    response = await _post(_app(service, _DownReauth()))

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert response.headers["cache-control"] == "no-store"
    assert service.calls == []


async def test_a_wrong_password_counts_in_the_shared_reauth_limiter() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    service, reauth = _Service(OwnerTransferred()), _Reauth(password_ok=False)
    app = _app(service, reauth, limiter=limiter)

    first = await _post(app)
    second = await _post(app)

    assert first.status_code == 403
    assert second.status_code == 429
    assert "retry-after" in second.headers
    assert len(reauth.calls) == 1
    assert service.calls == []


async def test_a_malformed_id_is_404_without_verifying_the_password_or_calling_the_service() -> None:
    service, reauth = _Service(OwnerTransferred()), _Reauth()

    response = await _post(_app(service, reauth), "no-es-un-uuid")

    assert response.status_code == 404
    assert response.json()["code"] == "users.not_found"
    assert service.calls == [] and reauth.calls == []


@pytest.mark.parametrize("body", [{}, {"current_password": ""}, {"current_password": "x" * 257}])
async def test_an_invalid_body_is_422_and_nothing_is_called(body: object) -> None:
    service, reauth = _Service(OwnerTransferred()), _Reauth()

    response = await _post(_app(service, reauth), body=body)

    assert response.status_code == 422
    assert service.calls == [] and reauth.calls == []


async def test_without_owner_transfer_it_is_403_permission_denied_and_nothing_is_called() -> None:
    service, reauth = _Service(OwnerTransferred()), _Reauth()
    permissions = ROLE_PACKAGES[Role.OWNER] - {Permission.OWNER_TRANSFER}

    response = await _post(_app(service, reauth, permissions=permissions))

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert service.calls == [] and reauth.calls == []
