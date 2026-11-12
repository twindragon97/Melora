"""M24c-4 S5a: ficha de una cuenta en la cola de admin, con lector doble.

El SQL (orden, predicados compartidos con la lista) es la integración, que es otra pieza.
Aquí: mapeo de estado, `prioritised`, progreso, claves prohibidas, permiso, 404 y 503.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI

from melora.acquisition.admin_queue_account import (
    AccountQueueDetail,
    AccountQueueJob,
    AccountRef,
    admin_account_queue_body,
    job_state_of,
)
from melora.acquisition.models import JobState
from melora.identity.permission_store import (
    CurrentAccountPermissions,
    EffectivePermissions,
)
from melora.identity.permissions import ROLE_PACKAGES, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.interfaces.http.routes.admin_downloads_queue_account import (
    build_admin_downloads_queue_account_router,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.admin_account_interest import AdminAccountInterest

NOW = datetime(2026, 11, 11, 10, 0, tzinfo=timezone.utc)
ACCOUNT_ID = uuid.UUID(int=7)
URL = f"/api/v1/admin/downloads/queue/accounts/{ACCOUNT_ID}"

FORBIDDEN_KEYS = {"requester_count", "requesters", "origin", "version", "paused_by_you", "is_paused", "accounts"}


def _job(n: int, state: JobState, *, prioritised: bool = False, done: int = 0) -> AccountQueueJob:
    return AccountQueueJob(
        job_id=uuid.UUID(int=100 + n),
        track_id=uuid.UUID(int=200 + n),
        title=f"Song {n}",
        artist="AC/DC",
        job_state=state,
        phase=None,
        bytes_done=done,
        bytes_total=None if done == 0 else done * 2,
        is_prioritised=prioritised,
    )


def _detail(jobs: list[AccountQueueJob], *, download_next_available: bool = True) -> AccountQueueDetail:
    return AccountQueueDetail(
        account=AccountRef(user_id=ACCOUNT_ID, display_name="Joel", username="joel"),
        jobs=jobs,
        generated_at=NOW,
        download_next_available=download_next_available,
    )


def _body(jobs: list[AccountQueueJob], *, download_next_available: bool = True) -> dict:
    return admin_account_queue_body(
        _detail(jobs, download_next_available=download_next_available),
        progress_cache=None,
        artwork_of=lambda track_id: None,
    )


def test_body_carries_download_next_available_as_a_bool() -> None:
    assert _body([], download_next_available=True)["download_next_available"] is True
    assert _body([], download_next_available=False)["download_next_available"] is False


def _all_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in _all_keys(item)}
    if isinstance(value, list):
        return {key for item in value for key in _all_keys(item)}
    return set()


def test_state_comes_from_the_job_not_the_row() -> None:
    assert job_state_of(JobState.DOWNLOADING) == "downloading"
    assert job_state_of(JobState.VALIDATING) == "downloading"
    for waiting in (JobState.REQUESTED, JobState.RESOLVING, JobState.QUEUED, JobState.PAUSED):
        assert job_state_of(waiting) == "queued"


def test_body_keeps_the_given_order_and_marks_prioritised() -> None:
    body = _body(
        [
            _job(1, JobState.DOWNLOADING, done=50),
            _job(2, JobState.QUEUED, prioritised=True),
            _job(3, JobState.PAUSED),
        ]
    )

    assert [job["title"] for job in body["jobs"]] == ["Song 1", "Song 2", "Song 3"]
    assert [job["state"] for job in body["jobs"]] == ["downloading", "queued", "queued"]
    assert [job["prioritised"] for job in body["jobs"]] == [False, True, False]
    assert body["jobs"][0]["progress"] == {"bytes_done": 50, "bytes_total": 100}
    assert body["account"] == {"user_id": str(ACCOUNT_ID), "display_name": "Joel", "username": "joel"}
    assert body["generated_at"] == NOW.isoformat()


def test_body_has_no_forbidden_keys() -> None:
    body = _body([_job(1, JobState.DOWNLOADING), _job(2, JobState.QUEUED)])

    assert _all_keys(body).isdisjoint(FORBIDDEN_KEYS)
    assert set(body["jobs"][0]) == {
        "job_id", "track_id", "title", "artist", "artwork", "state", "progress", "prioritised",
    }


# --- ruta -----------------------------------------------------------------------------------


class _Reader:
    def __init__(self, outcome: AccountQueueDetail | None | Exception) -> None:
        self.outcome = outcome
        self.calls: list[uuid.UUID] = []

    async def read(self, user_id: uuid.UUID) -> AccountQueueDetail | None:
        self.calls.append(user_id)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _Store:
    def __init__(self, role: Role) -> None:
        self._role = role

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=ROLE_PACKAGES[self._role], version=1)

    async def load_current(self, user_id: uuid.UUID) -> CurrentAccountPermissions:
        return CurrentAccountPermissions(
            role=self._role, status="active", effective=EffectivePermissions(permissions=ROLE_PACKAGES[self._role], version=1)
        )


def _app(
    reader: _Reader,
    *,
    role: Role = Role.ADMIN,
    interest: AdminAccountInterest | None = None,
    store: object | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(build_admin_downloads_queue_account_router(reader, interest=interest))  # type: ignore[arg-type]
    app.state.permission_store = store or _Store(role)
    now = datetime.now(timezone.utc)
    session = AuthenticatedSession(
        user_id=uuid.UUID(int=1),
        session_id=uuid.UUID(int=99),
        role=role.value,
        remember_device=False,
        access_token_expires_at=now + timedelta(hours=1),
        reauth_at=now,
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    app.add_middleware(ResponseHeadersMiddleware)
    return app


async def _get(app: FastAPI, url: str = URL) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        return await client.get(url)


async def test_admin_gets_the_account_with_no_store() -> None:
    reader = _Reader(_detail([_job(1, JobState.DOWNLOADING), _job(2, JobState.QUEUED)]))

    response = await _get(_app(reader))

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert [job["state"] for job in response.json()["jobs"]] == ["downloading", "queued"]
    assert reader.calls == [ACCOUNT_ID]


async def test_account_without_jobs_is_200_with_empty_list() -> None:
    response = await _get(_app(_Reader(_detail([]))))

    assert response.status_code == 200
    assert response.json()["jobs"] == []


async def test_unknown_account_is_404_users_not_found() -> None:
    response = await _get(_app(_Reader(None)))

    assert response.status_code == 404
    assert response.json()["code"] == "users.not_found"


async def test_malformed_id_is_the_same_404_without_reading() -> None:
    reader = _Reader(_detail([]))

    response = await _get(_app(reader), "/api/v1/admin/downloads/queue/accounts/not-a-uuid")

    assert response.status_code == 404
    assert response.json()["code"] == "users.not_found"
    assert reader.calls == []


async def test_user_without_permission_is_403_and_does_not_read() -> None:
    reader = _Reader(_detail([]))

    response = await _get(_app(reader, role=Role.LISTENER))

    assert response.status_code == 403
    assert reader.calls == []


async def test_database_down_is_503_with_retry_after() -> None:
    response = await _get(_app(_Reader(DatabaseUnavailableError("boom"))))

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"


# --- interés (S5b) ----------------------------------------------------------------------------

ADMIN_USER = uuid.UUID(int=1)
ADMIN_SESSION = uuid.UUID(int=99)


class _DegradedAfterGuardStore(_Store):
    """La guarda ve a un admin; la relectura, a un oyente."""

    async def load_current(self, user_id: uuid.UUID) -> CurrentAccountPermissions:
        return CurrentAccountPermissions(
            role=Role.LISTENER,
            status="active",
            effective=EffectivePermissions(permissions=ROLE_PACKAGES[Role.LISTENER], version=2),
        )


async def test_get_registers_interest_in_that_account() -> None:
    interest = AdminAccountInterest()

    response = await _get(_app(_Reader(_detail([])), interest=interest))

    assert response.status_code == 200
    assert interest.sessions_for(ACCOUNT_ID) == {ADMIN_SESSION: ADMIN_USER}


async def test_register_false_does_not_register() -> None:
    interest = AdminAccountInterest()

    response = await _get(_app(_Reader(_detail([])), interest=interest), URL + "?register=false")

    assert response.status_code == 200
    assert interest.sessions_for(ACCOUNT_ID) == {}


async def test_unknown_account_leaves_no_interest() -> None:
    interest = AdminAccountInterest()

    response = await _get(_app(_Reader(None), interest=interest))

    assert response.status_code == 404
    assert interest.sessions_for(ACCOUNT_ID) == {}


async def test_database_down_leaves_no_interest() -> None:
    interest = AdminAccountInterest()

    response = await _get(_app(_Reader(DatabaseUnavailableError("boom")), interest=interest))

    assert response.status_code == 503
    assert interest.sessions_for(ACCOUNT_ID) == {}


OTHER_ACCOUNT_ID = uuid.UUID(int=8)


class _ReaderNotingAnotherAccountThen:
    """Mientras lee la cuenta de joel, la misma sesión anota la de marta; luego falla como se pida."""

    def __init__(self, interest: AdminAccountInterest, outcome: AccountQueueDetail | None | Exception) -> None:
        self._interest = interest
        self._outcome = outcome

    async def read(self, user_id: uuid.UUID) -> AccountQueueDetail | None:
        self._interest.register(ADMIN_SESSION, ADMIN_USER, OTHER_ACCOUNT_ID)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


async def test_late_failure_of_one_account_keeps_the_newer_note_of_another() -> None:
    for outcome in (None, DatabaseUnavailableError("boom")):
        interest = AdminAccountInterest()

        response = await _get(_app(_ReaderNotingAnotherAccountThen(interest, outcome), interest=interest))  # type: ignore[arg-type]

        assert response.status_code in (404, 503)
        assert interest.sessions_for(OTHER_ACCOUNT_ID) == {ADMIN_SESSION: ADMIN_USER}
        assert interest.sessions_for(ACCOUNT_ID) == {}


class _ReaderNotingTheSameAccountThen(_ReaderNotingAnotherAccountThen):
    """Mientras falla la primera petición por joel, la misma sesión vuelve a pedir joel (la segunda)."""

    async def read(self, user_id: uuid.UUID) -> AccountQueueDetail | None:
        self._interest.register(ADMIN_SESSION, ADMIN_USER, ACCOUNT_ID)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


async def test_late_failure_keeps_the_newer_note_of_the_same_account() -> None:
    for outcome in (None, DatabaseUnavailableError("boom")):
        interest = AdminAccountInterest()

        response = await _get(_app(_ReaderNotingTheSameAccountThen(interest, outcome), interest=interest))  # type: ignore[arg-type]

        assert response.status_code in (404, 503)
        assert interest.sessions_for(ACCOUNT_ID) == {ADMIN_SESSION: ADMIN_USER}


async def test_error_building_the_body_leaves_no_interest_and_does_not_notify(monkeypatch) -> None:
    from melora.interfaces.http.routes import admin_downloads_queue_account as route_module

    def boom(*args: object, **kwargs: object) -> dict:
        raise RuntimeError("cuerpo roto")

    monkeypatch.setattr(route_module, "admin_account_queue_body", boom)
    interest = AdminAccountInterest()
    noted: list[int] = []
    app = FastAPI()
    app.include_router(
        build_admin_downloads_queue_account_router(
            _Reader(_detail([])), interest=interest, on_noted=lambda: noted.append(1)  # type: ignore[arg-type]
        )
    )
    app.state.permission_store = _Store(Role.ADMIN)
    now = datetime.now(timezone.utc)
    session = AuthenticatedSession(
        user_id=ADMIN_USER, session_id=ADMIN_SESSION, role=Role.ADMIN.value, remember_device=False,
        access_token_expires_at=now + timedelta(hours=1), reauth_at=now,
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t") as client:
        response = await client.get(URL)

    assert response.status_code == 500
    assert interest.sessions_for(ACCOUNT_ID) == {}
    assert noted == []


async def test_unexpected_error_in_the_read_leaves_no_interest() -> None:
    interest = AdminAccountInterest()
    app = _app(_Reader(RuntimeError("inesperado")), interest=interest)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t") as client:
        response = await client.get(URL)

    assert response.status_code == 500
    assert interest.sessions_for(ACCOUNT_ID) == {}


async def test_cancellation_in_the_read_leaves_no_interest() -> None:
    import asyncio

    interest = AdminAccountInterest()
    app = _app(_Reader(asyncio.CancelledError()), interest=interest)

    try:
        await _get(app)
    except BaseException:  # noqa: BLE001 - la cancelación se propaga hasta el cliente de prueba
        pass

    assert interest.sessions_for(ACCOUNT_ID) == {}


async def test_permission_lost_between_guard_and_note_forgets_the_session() -> None:
    interest = AdminAccountInterest()
    reader = _Reader(_detail([]))
    app = _app(reader, interest=interest, store=_DegradedAfterGuardStore(Role.ADMIN))

    response = await _get(app)

    assert response.status_code == 403
    assert interest.sessions_for(ACCOUNT_ID) == {}
    assert reader.calls == []


async def test_user_without_permission_never_registers() -> None:
    interest = AdminAccountInterest()

    response = await _get(_app(_Reader(_detail([])), role=Role.LISTENER, interest=interest))

    assert response.status_code == 403
    assert interest.sessions_for(ACCOUNT_ID) == {}
