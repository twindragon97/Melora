"""M24c-6 S7f: `POST /api/v1/admin/downloads/failed-jobs/retry` con un servicio falso."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI

from melora.acquisition.failed_jobs_retry import FailedJobsRetryDeniedError, FailedJobsRetryResult
from melora.acquisition.failed_jobs_selection import RetryCountChangedError, RetryTooManyError
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.admin_downloads_failed_jobs import build_admin_downloads_failed_jobs_router
from melora.platform.errors import DatabaseUnavailableError

URL = "/api/v1/admin/downloads/failed-jobs/retry"
ADMIN_USER_ID = uuid.UUID(int=1)
ADMIN_SESSION_ID = uuid.UUID(int=99)


class _Service:
    """Doble de `FailedJobsRetry`: anota las llamadas y devuelve 4 jobs / 6 solicitantes (o lanza `outcome`)."""

    def __init__(self, outcome: Exception | None = None) -> None:
        self.outcome = outcome
        self.calls: list[tuple[uuid.UUID, uuid.UUID, int]] = []

    async def retry(
        self, *, actor_user_id: uuid.UUID, actor_session_id: uuid.UUID, expected: int
    ) -> FailedJobsRetryResult:
        self.calls.append((actor_user_id, actor_session_id, expected))
        if self.outcome is not None:
            raise self.outcome
        return FailedJobsRetryResult(retried_jobs=4, requesters=6)


class _Store:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _app(service: _Service, permissions: frozenset[Permission] | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(build_admin_downloads_failed_jobs_router(service))  # type: ignore[arg-type]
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


async def _post(app: FastAPI, json: object) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.post(URL, json=json)


async def test_an_admin_retries_as_themselves_and_gets_the_exact_counts_no_store() -> None:
    service = _Service()

    response = await _post(_app(service), {"expected": 7})

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"retried_jobs": 4, "requesters": 6}
    assert service.calls == [(ADMIN_USER_ID, ADMIN_SESSION_ID, 7)]


async def test_zero_is_a_valid_expected() -> None:
    service = _Service()

    response = await _post(_app(service), {"expected": 0})

    assert response.status_code == 200
    assert service.calls[0][2] == 0


async def test_a_changed_count_is_409_with_the_current_retryable_failed_in_the_body() -> None:
    response = await _post(_app(_Service(RetryCountChangedError(12))), {"expected": 7})

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["code"] == "downloads.retry_count_changed"
    assert response.json()["retryable_failed"] == 12


async def test_too_many_jobs_is_422_with_its_own_code() -> None:
    response = await _post(_app(_Service(RetryTooManyError())), {"expected": 7})

    assert response.status_code == 422
    assert response.json()["code"] == "downloads.retry_too_many"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "body",
    [{"expected": -1}, {}, {"expected": "3"}, {"expected": 3.5}, {"expected": True}, {"expected": None}],
    ids=["negative", "missing", "string", "float", "bool", "null"],
)
async def test_an_invalid_expected_is_the_common_validation_error_and_the_service_is_not_called(
    body: object,
) -> None:
    service = _Service()

    response = await _post(_app(service), body)

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert service.calls == []


async def test_queue_read_without_queue_manage_is_403_and_nothing_is_retried() -> None:
    service = _Service()
    app = _app(service, frozenset({Permission.DOWNLOADS_QUEUE_READ}))

    response = await _post(app, {"expected": 1})

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert service.calls == []


async def test_an_actor_who_lost_access_inside_the_service_transaction_is_403() -> None:
    response = await _post(_app(_Service(FailedJobsRetryDeniedError())), {"expected": 1})

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"


async def test_a_database_failure_is_503_unavailable_with_retry_after() -> None:
    response = await _post(_app(_Service(DatabaseUnavailableError("down"))), {"expected": 1})

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert response.headers["retry-after"] == "5"
    assert response.headers["cache-control"] == "no-store"
