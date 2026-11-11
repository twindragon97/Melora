"""M24c-1a S1: `GET /admin/downloads/queue` con un lector doble.

Las consultas contra Postgres (job compartido, `awaiting_pick`, `failed` sin solicitantes,
foto coherente) son la integración, que es otra pieza. Aquí: permiso, forma, pausa y freno,
`register`, `no-store` y la lista de clases reintentables que entra en el SQL.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.acquisition import admin_queue, failed_predicate
from melora.acquisition.admin_queue import (
    AdminQueueSnapshot,
    QueueAccount,
    QueueBrake,
    QueueStats,
    _brake_of,
)
from melora.acquisition.queue_pause import PausedBy, QueuePauseDeniedError, QueuePauseState
from melora.identity.permission_store import (
    CurrentAccountPermissions,
    EffectivePermissions,
    UnknownUserError,
)
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.admin_downloads_queue import build_admin_downloads_queue_router
from melora.interfaces.http.response_headers import ResponseHeadersMiddleware
from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.admin_queue_interest import AdminQueueInterest

NOW = datetime(2026, 11, 9, 13, 20, tzinfo=timezone.utc)
ACCOUNT_ID = uuid.UUID(int=7)
URL = "/api/v1/admin/downloads/queue"


def _snapshot(
    *, pause: QueuePauseState | None = None, brake: QueueBrake | None = None
) -> AdminQueueSnapshot:
    return AdminQueueSnapshot(
        stats=QueueStats(downloading=2, queued=4, failed=9, retryable_failed=7),
        accounts=[
            QueueAccount(
                user_id=ACCOUNT_ID,
                username="joel",
                display_name="Joel",
                avatar_version=None,
                jobs=3,
                tag="active",
            )
        ],
        pause=pause or QueuePauseState(paused_at=None, paused_by=None),
        brake=brake or QueueBrake(state="none", reason=None, until=None),
        max_parallel_jobs=2,
        generated_at=NOW,
    )


class _Reader:
    def __init__(self, outcome: AdminQueueSnapshot | Exception) -> None:
        self.outcome = outcome
        self.calls = 0

    async def read(self) -> AdminQueueSnapshot:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _Pause:
    """Doble de `QueuePause`: anota las llamadas y devuelve `outcome` (o lo lanza)."""

    def __init__(self, outcome: QueuePauseState | Exception | None = None) -> None:
        self.outcome = outcome or QueuePauseState(paused_at=None, paused_by=None)
        self.calls: list[tuple[str, uuid.UUID, uuid.UUID]] = []

    async def pause(self, *, actor_user_id: uuid.UUID, actor_session_id: uuid.UUID) -> QueuePauseState:
        return self._answer("pause", actor_user_id, actor_session_id)

    async def resume(self, *, actor_user_id: uuid.UUID, actor_session_id: uuid.UUID) -> QueuePauseState:
        return self._answer("resume", actor_user_id, actor_session_id)

    def _answer(self, name: str, user_id: uuid.UUID, session_id: uuid.UUID) -> QueuePauseState:
        self.calls.append((name, user_id, session_id))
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
            role=self._role,
            status="active",
            effective=EffectivePermissions(permissions=ROLE_PACKAGES[self._role], version=1),
        )


class _RereadStore:
    """`load` (la guarda) ve a un admin activo; `load_current` (la relectura) da `after_guard`."""

    def __init__(self, after_guard: CurrentAccountPermissions | Exception) -> None:
        self._after_guard = after_guard
        self.load_calls = 0
        self.load_current_calls = 0

    @property
    def calls(self) -> int:
        return self.load_calls + self.load_current_calls

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        self.load_calls += 1
        return EffectivePermissions(permissions=ROLE_PACKAGES[Role.ADMIN], version=1)

    async def load_current(self, user_id: uuid.UUID) -> CurrentAccountPermissions:
        self.load_current_calls += 1
        if isinstance(self._after_guard, Exception):
            raise self._after_guard
        return self._after_guard


def _current(role: Role, *, status: str = "active", permissions: frozenset[Permission] | None = None):
    package = ROLE_PACKAGES[role] if permissions is None else permissions
    return CurrentAccountPermissions(
        role=role, status=status, effective=EffectivePermissions(permissions=package, version=2)
    )


def _app(
    reader: _Reader,
    *,
    role: Role = Role.ADMIN,
    interest: AdminQueueInterest | None = None,
    store: object | None = None,
    queue_pause: object | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_admin_downloads_queue_router(
            reader,  # type: ignore[arg-type]
            interest or AdminQueueInterest(),
            queue_pause or _Pause(),  # type: ignore[arg-type]
        )
    )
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


async def _get(app: FastAPI, query: str = "") -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.get(URL + query)


async def test_admin_gets_the_documented_shape_with_no_store() -> None:
    response = await _get(_app(_Reader(_snapshot())))

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "stats": {"downloading": 2, "queued": 4, "failed": 9, "retryable_failed": 7},
        "accounts": [
            {
                "user_id": str(ACCOUNT_ID),
                "display_name": "Joel",
                "username": "joel",
                "avatar_version": None,
                "jobs": 3,
                "tag": "active",
            }
        ],
        "pause": {"paused": False, "paused_at": None, "paused_by": None},
        "brake": {"state": "none", "reason": None, "until": None},
        "max_parallel_jobs": 2,
        "max_parallel_jobs_limit": 4,
        "generated_at": NOW.isoformat(),
    }


async def test_a_listener_gets_403_no_store_and_the_reader_is_not_called() -> None:
    reader = _Reader(_snapshot())

    response = await _get(_app(reader, role=Role.LISTENER))

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert response.headers["cache-control"] == "no-store"
    assert reader.calls == 0


async def test_a_queue_paused_by_an_existing_account_reports_who() -> None:
    pause = QueuePauseState(paused_at=NOW, paused_by=PausedBy(ACCOUNT_ID, "Joel"))

    response = await _get(_app(_Reader(_snapshot(pause=pause))))

    assert response.json()["pause"] == {
        "paused": True,
        "paused_at": NOW.isoformat(),
        "paused_by": {"user_id": str(ACCOUNT_ID), "display_name": "Joel"},
    }


async def test_a_queue_paused_by_a_deleted_account_reports_deleted() -> None:
    pause = QueuePauseState(paused_at=NOW, paused_by=PausedBy(ACCOUNT_ID, None))

    response = await _get(_app(_Reader(_snapshot(pause=pause))))

    assert response.json()["pause"] == {
        "paused": True,
        "paused_at": NOW.isoformat(),
        "paused_by": {"deleted": True},
    }


async def test_a_running_queue_reports_a_null_pause() -> None:
    response = await _get(_app(_Reader(_snapshot())))

    assert response.json()["pause"] == {"paused": False, "paused_at": None, "paused_by": None}


async def test_an_active_brake_reports_state_reason_and_end() -> None:
    until = NOW + timedelta(minutes=5)
    brake = QueueBrake(state="active", reason="rate_limited", until=until)

    response = await _get(_app(_Reader(_snapshot(brake=brake))))

    assert response.json()["brake"] == {
        "state": "active",
        "reason": "rate_limited",
        "until": until.isoformat(),
    }


@pytest.mark.parametrize(
    ("query", "is_registered"), [("?register=false", False), ("?register=true", True), ("", True)]
)
async def test_register_notes_the_session_interest_only_when_true(query: str, is_registered: bool) -> None:
    interest = AdminQueueInterest()

    response = await _get(_app(_Reader(_snapshot()), interest=interest), query)

    assert response.status_code == 200
    assert response.json()["stats"]["queued"] == 4
    expected = {uuid.UUID(int=99): uuid.UUID(int=1)} if is_registered else {}
    assert interest.sessions() == expected


async def test_a_403_never_notes_interest_even_with_register_true() -> None:
    interest = AdminQueueInterest()

    response = await _get(_app(_Reader(_snapshot()), role=Role.LISTENER, interest=interest), "?register=true")

    assert response.status_code == 403
    assert interest.sessions() == {}


async def test_a_permission_revoked_after_the_guard_is_403_and_the_note_is_forgotten() -> None:
    interest = AdminQueueInterest()
    store = _RereadStore(_current(Role.ADMIN, permissions=frozenset()))
    reader = _Reader(_snapshot())

    response = await _get(_app(reader, interest=interest, store=store), "?register=true")

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert response.headers["cache-control"] == "no-store"
    assert interest.sessions() == {}
    assert store.calls == 2
    assert reader.calls == 0


async def test_a_role_demoted_between_the_guard_and_register_is_403_and_the_note_is_forgotten() -> None:
    interest = AdminQueueInterest()
    store = _RereadStore(_current(Role.LISTENER))
    reader = _Reader(_snapshot())

    response = await _get(_app(reader, interest=interest, store=store), "?register=true")

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert interest.sessions() == {}
    assert (store.load_calls, store.load_current_calls) == (1, 1)
    assert reader.calls == 0


async def test_a_disabled_account_on_the_reread_is_403_and_the_note_is_forgotten() -> None:
    interest = AdminQueueInterest()
    store = _RereadStore(_current(Role.ADMIN, status="disabled"))
    reader = _Reader(_snapshot())

    response = await _get(_app(reader, interest=interest, store=store), "?register=true")

    assert response.status_code == 403
    assert interest.sessions() == {}
    assert reader.calls == 0


async def test_an_account_gone_on_the_reread_is_403_and_the_note_is_forgotten() -> None:
    interest = AdminQueueInterest()
    store = _RereadStore(UnknownUserError("gone"))
    reader = _Reader(_snapshot())

    response = await _get(_app(reader, interest=interest, store=store), "?register=true")

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert interest.sessions() == {}
    assert reader.calls == 0


async def test_a_database_failure_on_the_reread_is_503_and_the_note_is_forgotten() -> None:
    interest = AdminQueueInterest()
    store = _RereadStore(DatabaseUnavailableError())
    reader = _Reader(_snapshot())

    response = await _get(_app(reader, interest=interest, store=store), "?register=true")

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert response.headers["cache-control"] == "no-store"
    assert store.calls == 2
    assert interest.sessions() == {}
    assert reader.calls == 0


async def test_an_unexpected_failure_on_the_reread_still_forgets_the_note() -> None:
    interest = AdminQueueInterest()
    store = _RereadStore(ValueError("'rol-desconocido' is not a valid Role"))
    reader = _Reader(_snapshot())

    # ASGITransport re-lanza la excepcion no traducida; lo que importa es que no deja anotacion.
    with pytest.raises(ValueError):
        await _get(_app(reader, interest=interest, store=store), "?register=true")

    assert store.load_current_calls == 1
    assert interest.sessions() == {}
    assert reader.calls == 0


async def test_register_false_reads_the_permission_only_once() -> None:
    interest = AdminQueueInterest()
    store = _RereadStore(_current(Role.ADMIN, permissions=frozenset()))

    response = await _get(_app(_Reader(_snapshot()), interest=interest, store=store), "?register=false")

    assert response.status_code == 200
    assert store.calls == 1
    assert interest.sessions() == {}


async def test_an_invalid_register_is_422_no_store() -> None:
    reader = _Reader(_snapshot())

    response = await _get(_app(reader), "?register=quizas")

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert response.headers["cache-control"] == "no-store"
    assert reader.calls == 0


async def test_database_down_is_503_with_retry_after_and_no_store() -> None:
    response = await _get(_app(_Reader(DatabaseUnavailableError("caida"))))

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert response.headers["retry-after"] == "5"
    assert response.headers["cache-control"] == "no-store"


def test_only_retryable_failure_classes_enter_the_retryable_count() -> None:
    retryable = failed_predicate.RETRYABLE_FAILURES_SQL

    assert retryable == "('rate_limited', 'transient', 'unavailable')"
    assert failed_predicate.COUNTED_RETRYABLE_FAILED_SQL in str(admin_queue._STATS_SQL)
    assert "NOT EXISTS" in failed_predicate.TRACK_UNAVAILABLE_SQL
    assert failed_predicate.TRACK_UNAVAILABLE_SQL in str(admin_queue._STATS_SQL)
    for permanent in ("upstream_changed", "not_found", "forbidden", "validation", "poison"):
        assert permanent not in retryable


def _scheduler_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "brake_level": 0,
        "brake_until": None,
        "brake_reason": None,
        "brake_forgotten": False,
        "generated_at": NOW,
    }
    return row | overrides


def test_brake_is_none_at_level_zero() -> None:
    assert _brake_of(_scheduler_row()) == QueueBrake(state="none", reason=None, until=None)


def test_brake_is_none_when_lazily_forgotten_even_with_a_stale_level() -> None:
    row = _scheduler_row(
        brake_level=2, brake_until=NOW - timedelta(hours=2), brake_reason="bot_check", brake_forgotten=True
    )

    assert _brake_of(row) == QueueBrake(state="none", reason=None, until=None)


def test_brake_is_active_until_its_end_then_recovering() -> None:
    until = NOW + timedelta(minutes=1)
    active = _brake_of(_scheduler_row(brake_level=1, brake_until=until, brake_reason="rate_limited"))
    recovering = _brake_of(
        _scheduler_row(brake_level=1, brake_until=NOW - timedelta(seconds=1), brake_reason="rate_limited")
    )

    assert active == QueueBrake(state="active", reason="rate_limited", until=until)
    assert recovering.state == "recovering"


# -- M24c-2 S3b-1: PUT/DELETE /queue/pause ------------------------------------

PAUSE_URL = URL + "/pause"
ADMIN_USER_ID = uuid.UUID(int=1)
ADMIN_SESSION_ID = uuid.UUID(int=99)


class _PermissionsStore(_Store):
    """Una cuenta con exactamente `permissions`, sea cual sea su rol."""

    def __init__(self, permissions: frozenset[Permission]) -> None:
        super().__init__(Role.ADMIN)
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


async def _send(app: FastAPI, method: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.request(method, PAUSE_URL)


@pytest.mark.parametrize("method, service_call", [("PUT", "pause"), ("DELETE", "resume")])
async def test_an_admin_changes_the_pause_as_themselves_with_no_store(method: str, service_call: str) -> None:
    state = QueuePauseState(paused_at=NOW, paused_by=PausedBy(ADMIN_USER_ID, "Joel"))
    pause = _Pause(state)

    response = await _send(_app(_Reader(_snapshot()), queue_pause=pause), method)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "paused": True,
        "paused_at": NOW.isoformat(),
        "paused_by": {"user_id": str(ADMIN_USER_ID), "display_name": "Joel"},
    }
    assert pause.calls == [(service_call, ADMIN_USER_ID, ADMIN_SESSION_ID)]


async def test_a_resumed_queue_reports_no_pause_and_a_deleted_actor_says_so() -> None:
    resumed = await _send(_app(_Reader(_snapshot()), queue_pause=_Pause()), "DELETE")
    orphan = QueuePauseState(paused_at=NOW, paused_by=PausedBy(ADMIN_USER_ID, None))
    deleted = await _send(_app(_Reader(_snapshot()), queue_pause=_Pause(orphan)), "PUT")

    assert resumed.json() == {"paused": False, "paused_at": None, "paused_by": None}
    assert deleted.json()["paused_by"] == {"deleted": True}


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_a_listener_gets_403_on_the_write_and_nothing_is_changed(method: str) -> None:
    pause = _Pause()

    response = await _send(_app(_Reader(_snapshot()), role=Role.LISTENER, queue_pause=pause), method)

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert pause.calls == []


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_the_write_needs_manage_and_read_alone_is_403(method: str) -> None:
    pause = _Pause()
    store = _PermissionsStore(frozenset({Permission.DOWNLOADS_QUEUE_READ}))

    response = await _send(_app(_Reader(_snapshot()), store=store, queue_pause=pause), method)

    assert response.status_code == 403
    assert pause.calls == []


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_a_database_failure_is_503_unavailable_with_retry_after(method: str) -> None:
    pause = _Pause(DatabaseUnavailableError("down"))

    response = await _send(_app(_Reader(_snapshot()), queue_pause=pause), method)

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert response.headers["retry-after"] == "5"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_an_actor_who_lost_access_inside_the_service_transaction_is_403(method: str) -> None:
    pause = _Pause(QueuePauseDeniedError())

    response = await _send(_app(_Reader(_snapshot()), queue_pause=pause), method)

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert "downloads.queue" not in response.text


async def test_the_503_log_names_the_cause_class_and_sqlstate_but_not_its_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _Driver(Exception):
        sqlstate = "55P03"

    cause = OperationalError("UPDATE acquisition_scheduler", {}, _Driver("secret-detail"))
    failure = DatabaseUnavailableError("down")
    failure.__cause__ = cause

    with caplog.at_level("ERROR"):
        response = await _send(_app(_Reader(_snapshot()), queue_pause=_Pause(failure)), "PUT")

    assert response.status_code == 503
    assert "cause=OperationalError" in caplog.text
    assert "sqlstate=55P03" in caplog.text
    assert "secret-detail" not in caplog.text
