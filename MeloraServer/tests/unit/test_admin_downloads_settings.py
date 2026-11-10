"""M24c-3 S4a: `PUT /api/v1/admin/downloads/settings/max-parallel-jobs` con un servicio falso."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.acquisition.max_parallel_jobs import MaxParallelJobsDeniedError
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.admin_downloads_settings import build_admin_downloads_settings_router
from melora.platform.errors import DatabaseUnavailableError

URL = "/api/v1/admin/downloads/settings/max-parallel-jobs"
ADMIN_USER_ID = uuid.UUID(int=1)
ADMIN_SESSION_ID = uuid.UUID(int=99)


class _Service:
    """Doble de `MaxParallelJobs`: anota las llamadas y devuelve el valor pedido (o lanza `outcome`)."""

    def __init__(self, outcome: Exception | None = None) -> None:
        self.outcome = outcome
        self.calls: list[tuple[int, uuid.UUID, uuid.UUID]] = []

    async def change(self, *, value: int, actor_user_id: uuid.UUID, actor_session_id: uuid.UUID) -> int:
        self.calls.append((value, actor_user_id, actor_session_id))
        if self.outcome is not None:
            raise self.outcome
        return value


class _Store:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _app(service: _Service, permissions: frozenset[Permission] | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(build_admin_downloads_settings_router(service))  # type: ignore[arg-type]
    app.state.permission_store = _Store(ROLE_PACKAGES[Role.ADMIN] if permissions is None else permissions)
    now = datetime.now(timezone.utc)
    session = AuthenticatedSession(
        user_id=ADMIN_USER_ID,
        session_id=ADMIN_SESSION_ID,
        role=Role.ADMIN.value,
        remember_device=False,
        access_token_expires_at=now + timedelta(hours=1),
        reauth_at=now,
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    app.add_middleware(ResponseHeadersMiddleware)
    return app


async def _put(app: FastAPI, *, json: object = None, content: bytes | None = None) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        if content is not None:
            return await client.put(URL, content=content, headers={"content-type": "application/json"})
        return await client.put(URL, json=json)


async def test_an_admin_changes_the_value_as_themselves_and_gets_it_back_with_the_limit_no_store() -> None:
    service = _Service()

    response = await _put(_app(service), json={"value": 3})

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"max_parallel_jobs": 3, "max_parallel_jobs_limit": 4}
    assert service.calls == [(3, ADMIN_USER_ID, ADMIN_SESSION_ID)]


@pytest.mark.parametrize("value", [1, 4])
async def test_the_bounds_of_the_range_are_accepted(value: int) -> None:
    response = await _put(_app(_Service()), json={"value": value})

    assert response.status_code == 200
    assert response.json()["max_parallel_jobs"] == value


@pytest.mark.parametrize(
    "body",
    [
        {"value": 5},
        {"value": 0},
        {"value": -1},
        {"value": "3"},
        {"value": True},
        {"value": 3.5},
        {"value": 3.0},
        {"value": None},
    ],
    ids=["5", "0", "negative", "string", "true", "3.5", "3.0", "null"],
)
async def test_an_invalid_value_is_422_with_its_own_code_and_the_service_is_not_called(body: object) -> None:
    service = _Service()

    response = await _put(_app(service), json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "downloads.max_parallel_jobs_out_of_range"
    assert response.headers["cache-control"] == "no-store"
    assert service.calls == []


@pytest.mark.parametrize(
    ("body", "raw"),
    [
        (None, b"{not json"),
        ([3], None),
        ({}, None),
        ({"other": 3}, None),
    ],
    ids=["not-json", "list", "empty-object", "no-value-key"],
)
async def test_a_malformed_body_is_the_common_validation_error_not_the_range_code(
    body: object, raw: bytes | None
) -> None:
    service = _Service()

    response = await _put(_app(service), json=body, content=raw)

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert response.json()["errors"][0]["field"] == "value"
    assert response.headers["cache-control"] == "no-store"
    assert service.calls == []


async def test_queue_manage_without_settings_manage_is_403_and_nothing_is_changed() -> None:
    service = _Service()
    app = _app(service, frozenset({Permission.DOWNLOADS_QUEUE_MANAGE, Permission.DOWNLOADS_QUEUE_READ}))

    response = await _put(app, json={"value": 3})

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert service.calls == []


async def test_a_listener_gets_403() -> None:
    service = _Service()

    response = await _put(_app(service, ROLE_PACKAGES[Role.LISTENER]), json={"value": 3})

    assert response.status_code == 403
    assert service.calls == []


async def test_an_actor_who_lost_access_inside_the_service_transaction_is_403() -> None:
    response = await _put(_app(_Service(MaxParallelJobsDeniedError())), json={"value": 3})

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert "downloads.queue" not in response.text


async def test_a_database_failure_is_503_unavailable_with_retry_after() -> None:
    response = await _put(_app(_Service(DatabaseUnavailableError("down"))), json={"value": 3})

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert response.headers["retry-after"] == "5"
    assert response.headers["cache-control"] == "no-store"


async def test_the_503_log_names_the_cause_class_and_sqlstate_but_not_its_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _Driver(Exception):
        sqlstate = "55P03"

    failure = DatabaseUnavailableError("down")
    failure.__cause__ = OperationalError("UPDATE acquisition_scheduler", {}, _Driver("secret-detail"))

    with caplog.at_level(logging.ERROR):
        response = await _put(_app(_Service(failure)), json={"value": 3})

    assert response.status_code == 503
    assert "cause=OperationalError" in caplog.text
    assert "sqlstate=55P03" in caplog.text
    assert "secret-detail" not in caplog.text
