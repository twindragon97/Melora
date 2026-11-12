"""M24c-7 S8d: `PUT|DELETE /api/v1/admin/downloads/jobs/{job_id}/priority` con un servicio falso."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI

from melora.acquisition.job_priority import (
    JobNotFoundError,
    JobNotQueuedError,
    JobPriorityDeniedError,
    JobPriorityResult,
)
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.admin_downloads_job_priority import build_admin_downloads_job_priority_router
from melora.platform.errors import DatabaseUnavailableError

JOB_ID = uuid.UUID(int=7)
URL = f"/api/v1/admin/downloads/jobs/{JOB_ID}/priority"
ADMIN_USER_ID = uuid.UUID(int=1)
ADMIN_SESSION_ID = uuid.UUID(int=99)


class _Service:
    """Doble de `JobPriority`: anota las llamadas; `set` devuelve prioritised=True y `clear` False."""

    def __init__(self, outcome: Exception | None = None) -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, uuid.UUID, uuid.UUID, uuid.UUID]] = []

    async def set(
        self, *, actor_user_id: uuid.UUID, actor_session_id: uuid.UUID, job_id: uuid.UUID
    ) -> JobPriorityResult:
        self.calls.append(("set", actor_user_id, actor_session_id, job_id))
        if self.outcome is not None:
            raise self.outcome
        return JobPriorityResult(job_id=job_id, prioritised=True)

    async def clear(
        self, *, actor_user_id: uuid.UUID, actor_session_id: uuid.UUID, job_id: uuid.UUID
    ) -> JobPriorityResult:
        self.calls.append(("clear", actor_user_id, actor_session_id, job_id))
        if self.outcome is not None:
            raise self.outcome
        return JobPriorityResult(job_id=job_id, prioritised=False)


class _Store:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _app(
    service: _Service,
    changed: list[int],
    permissions: frozenset[Permission] | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_admin_downloads_job_priority_router(
            service,  # type: ignore[arg-type]
            on_changed=lambda: changed.append(1),
        )
    )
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


async def _call(app: FastAPI, method: str, url: str = URL) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.request(method, url)


async def test_put_prioritises_as_the_admin_and_marks_the_hub_once() -> None:
    service = _Service()
    changed: list[int] = []

    response = await _call(_app(service, changed), "PUT")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"job_id": str(JOB_ID), "prioritised": True}
    assert service.calls == [("set", ADMIN_USER_ID, ADMIN_SESSION_ID, JOB_ID)]
    assert changed == [1]


async def test_delete_clears_the_priority_and_marks_the_hub_once() -> None:
    service = _Service()
    changed: list[int] = []

    response = await _call(_app(service, changed), "DELETE")

    assert response.status_code == 200
    assert response.json() == {"job_id": str(JOB_ID), "prioritised": False}
    assert service.calls == [("clear", ADMIN_USER_ID, ADMIN_SESSION_ID, JOB_ID)]
    assert changed == [1]


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_an_unknown_job_is_404_and_the_hub_is_not_marked(method: str) -> None:
    changed: list[int] = []

    response = await _call(_app(_Service(JobNotFoundError()), changed), method)

    assert response.status_code == 404
    assert response.json()["code"] == "downloads.job_not_found"
    assert response.headers["cache-control"] == "no-store"
    assert changed == []


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_a_path_that_is_not_a_uuid_is_the_same_404_and_the_service_is_not_called(method: str) -> None:
    service = _Service()
    changed: list[int] = []

    response = await _call(_app(service, changed), method, "/api/v1/admin/downloads/jobs/not-a-uuid/priority")

    assert response.status_code == 404
    assert response.json()["code"] == "downloads.job_not_found"
    assert service.calls == []
    assert changed == []


async def test_a_job_that_is_not_queued_is_409_and_the_hub_is_not_marked() -> None:
    changed: list[int] = []

    response = await _call(_app(_Service(JobNotQueuedError()), changed), "PUT")

    assert response.status_code == 409
    assert response.json()["code"] == "downloads.job_not_queued"
    assert changed == []


async def test_without_queue_manage_is_403_before_the_service_is_called() -> None:
    service = _Service()
    changed: list[int] = []
    app = _app(service, changed, frozenset({Permission.DOWNLOADS_QUEUE_READ}))

    response = await _call(app, "PUT")

    assert response.status_code == 403
    assert service.calls == []
    assert changed == []


async def test_an_actor_who_lost_access_inside_the_service_is_403_and_the_hub_is_not_marked() -> None:
    changed: list[int] = []

    response = await _call(_app(_Service(JobPriorityDeniedError()), changed), "DELETE")

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert changed == []


async def test_a_database_failure_is_503_unavailable_and_the_hub_is_not_marked() -> None:
    changed: list[int] = []

    response = await _call(_app(_Service(DatabaseUnavailableError("down")), changed), "PUT")

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert response.headers["retry-after"] == "5"
    assert changed == []
