"""`PATCH /me/email` (M24a-1b S1) sin base: motor doble que registra sentencias y colaboradores falsos.

La integración (índice único real, sesiones, auditoría en la base) es una pieza aparte.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import IntegrityError, OperationalError

from melora.identity import email_change as module
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.me_email import ME_EMAIL_PATH, build_me_email_router

_USER_ID = uuid.uuid4()
_SESSION_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=_SESSION_ID, role="listener", remember_device=False
)
_OLD_HASH = "hash-of-old"
_NEW_EMAIL = "ana.new@example.org"


class _Rows:
    def __init__(self, row: dict | None, rowcount: int = 1) -> None:
        self._row = row
        self.rowcount = rowcount

    def mappings(self) -> "_Rows":
        return self

    def first(self) -> dict | None:
        return self._row


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        yield self

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        self._engine.calls.append((statement, params))
        if self._engine.fail_with is not None and statement is module._UPDATE_EMAIL_SQL:
            raise self._engine.fail_with
        if statement is module._SELECT_PASSWORD_HASH_SQL:
            return _Rows(self._engine.user_row)
        if statement is module._LOCK_USER_SQL:
            return _Rows(self._engine.locked_row or self._engine.user_row)
        if statement is module._STAMP_REAUTH_SQL:
            return _Rows(None, rowcount=self._engine.stamped_rows)
        return _Rows(None)


class _Engine:
    def __init__(self) -> None:
        self.calls: list[tuple[object, dict | None]] = []
        self.user_row: dict | None = {"password_hash": _OLD_HASH, "status": "active"}
        self.locked_row: dict | None = None
        self.stamped_rows = 1
        self.fail_with: Exception | None = None

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)

    def statements(self) -> list[object]:
        return [statement for statement, _ in self.calls]


class _Hasher:
    """`old-password` es la actual."""

    def __init__(self) -> None:
        self.verify_calls: list[str] = []

    def hash_sync(self, password: str) -> str:
        return "decoy"

    async def verify(self, password: str, stored_hash: str) -> bool:
        self.verify_calls.append(password)
        return password == "old-password" and stored_hash == _OLD_HASH


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.engine = _Engine()
        self.hasher = _Hasher()
        self.recorded: list[object] = []

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.recorded.append(entry)

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            from melora.audit.entry import AuditActor
            from melora.identity.permissions import Role

            return AuditActor.user(
                user_id=user_id, display_name="Ana", role=Role.LISTENER, session_id=session_id
            )

        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)
        self.service = module.EmailChangeService(
            engine=self.engine,  # type: ignore[arg-type]
            hasher=self.hasher,  # type: ignore[arg-type]
        )

    def client(self, limit: int = 100) -> httpx.AsyncClient:
        app = FastAPI()
        app.include_router(
            build_me_email_router(self.service, RefreshSessionRateLimiter(limit_per_minute=limit))
        )
        app.dependency_overrides[require_session] = lambda: _SESSION
        install_error_handlers(app)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    def writes(self) -> list[object]:
        return [s for s in self.engine.statements() if s is not module._SELECT_PASSWORD_HASH_SQL]


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> _Harness:
    return _Harness(monkeypatch)


def _body(current: str = "old-password", email: str | None = _NEW_EMAIL) -> dict[str, str | None]:
    return {"current_password": current, "email": email}


async def test_success_sets_the_email_stamps_reauth_and_audits_without_values(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body())
    assert response.status_code == 204
    assert response.headers["cache-control"] == "no-store"
    update = next(p for s, p in harness.engine.calls if s is module._UPDATE_EMAIL_SQL)
    assert update["email"] == _NEW_EMAIL and update["user_id"] == _USER_ID
    stamp = [p for s, p in harness.engine.calls if s is module._STAMP_REAUTH_SQL]
    assert len(stamp) == 1
    assert stamp[0]["session_id"] == _SESSION_ID and stamp[0]["user_id"] == _USER_ID
    assert len(harness.recorded) == 1
    entry = harness.recorded[0]
    assert entry.action.value == "users.email.changed"
    assert entry.change_summary.as_json() == {"field": "email", "changed": True}
    assert _NEW_EMAIL not in repr(entry)


async def test_success_does_not_revoke_any_session(harness: _Harness) -> None:
    async with harness.client() as http:
        await http.patch(ME_EMAIL_PATH, json=_body())
    for statement in harness.engine.statements():
        assert "revoked_at = " not in str(statement)


@pytest.mark.parametrize("cleared", [None, "", "   "])
async def test_null_or_blank_email_stores_null(harness: _Harness, cleared: str | None) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body(email=cleared))
    assert response.status_code == 204
    update = next(p for s, p in harness.engine.calls if s is module._UPDATE_EMAIL_SQL)
    assert update["email"] is None
    assert len(harness.recorded) == 1


async def test_email_is_trimmed_before_storing(harness: _Harness) -> None:
    async with harness.client() as http:
        await http.patch(ME_EMAIL_PATH, json=_body(email=f"  {_NEW_EMAIL}  "))
    update = next(p for s, p in harness.engine.calls if s is module._UPDATE_EMAIL_SQL)
    assert update["email"] == _NEW_EMAIL


@pytest.mark.parametrize("bad", ["no-at-sign", "a@@b.c", "@b.c", "a@", "x" * 250 + "@b.co"])
async def test_invalid_email_is_400_and_never_touches_the_database(harness: _Harness, bad: str) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body(email=bad))
    assert response.status_code == 400
    assert response.json()["code"] == "users.email_invalid"
    assert harness.engine.calls == []
    assert harness.hasher.verify_calls == []
    assert bad not in response.text


async def test_wrong_current_password_is_403_and_writes_nothing(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body(current="nope-secret"))
    assert response.status_code == 403
    assert response.json()["code"] == "auth.invalid_current_password"
    assert harness.writes() == []
    assert harness.recorded == []
    assert "nope-secret" not in caplog.text and _NEW_EMAIL not in caplog.text


async def test_password_changed_between_verification_and_lock_is_rejected(harness: _Harness) -> None:
    harness.engine.locked_row = {"password_hash": "someone-else-changed-it", "status": "active"}
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body())
    assert response.status_code == 403
    assert module._UPDATE_EMAIL_SQL not in harness.engine.statements()
    assert harness.recorded == []


async def test_session_revoked_meanwhile_is_401_and_leaves_no_audit(harness: _Harness) -> None:
    harness.engine.stamped_rows = 0
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body())
    assert response.status_code == 401
    assert response.json()["code"] == "auth.session_revoked"
    assert harness.recorded == []


class _AsyncpgUniqueViolation(Exception):
    """Como `asyncpg.UniqueViolationError`: SQLSTATE y restricción en atributos, mensaje sin el índice."""

    sqlstate = "23505"
    constraint_name = "ux_app_user_email"


class _SqlalchemyAdapter(Exception):
    """Como `AsyncAdapt_asyncpg_dbapi.IntegrityError`: el error de asyncpg va en `__cause__`."""


def _wrapped_unique_violation() -> _SqlalchemyAdapter:
    adapter = _SqlalchemyAdapter("duplicate key value")  # sin el nombre del índice
    adapter.__cause__ = _AsyncpgUniqueViolation("duplicate key value")
    return adapter


@pytest.mark.parametrize(
    "orig", [_AsyncpgUniqueViolation("no name here"), _wrapped_unique_violation()]
)
async def test_unique_violation_is_detected_by_sqlstate_and_constraint_not_by_text(
    harness: _Harness, orig: Exception
) -> None:
    harness.engine.fail_with = IntegrityError("UPDATE app_user", {"email": _NEW_EMAIL}, orig)
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body())
    assert response.status_code == 409
    assert response.json()["code"] == "users.email_taken"


async def test_unique_violation_on_another_constraint_is_503(harness: _Harness) -> None:
    other = _AsyncpgUniqueViolation("duplicate key value violates unique constraint \"ux_app_user_email\"")
    other.constraint_name = "ux_app_user_username"
    harness.engine.fail_with = IntegrityError("UPDATE app_user", {"email": _NEW_EMAIL}, other)
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body())
    assert response.status_code == 503


@pytest.mark.parametrize(
    "escaped_email", [r"a\ud800@b.co", r"a@b\ud800.co"]
)
async def test_lone_surrogate_in_the_email_json_is_400_not_500(
    harness: _Harness, escaped_email: str
) -> None:
    # httpx no codifica un sustituto suelto: JSON ya escapado, como un cliente hostil.
    raw = ('{"current_password": "old-password", "email": "' + escaped_email + '"}').encode("ascii")
    async with harness.client() as http:
        response = await http.patch(
            ME_EMAIL_PATH, content=raw, headers={"content-type": "application/json"}
        )
    assert response.status_code == 400
    assert response.json()["code"] == "users.email_invalid"
    assert harness.engine.calls == []


async def test_lone_surrogate_in_current_password_is_422_and_never_reaches_the_hasher(
    harness: _Harness,
) -> None:
    # Medido: pydantic rechaza el sustituto suelto en un `str` con restricciones, asi que no llega a Argon2.
    # El JSON va ya escapado porque httpx no lo codifica.
    raw =('{"current_password": "old-\\ud800-password", "email": "' + _NEW_EMAIL + '"}').encode("ascii")
    async with harness.client() as http:
        response = await http.patch(
            ME_EMAIL_PATH, content=raw, headers={"content-type": "application/json"}
        )
    assert response.status_code == 422
    assert harness.hasher.verify_calls == []
    assert harness.engine.calls == []


@pytest.mark.parametrize("bad", ["a​@b.co", "a‮@b.co", "a\x00@b.co"])
async def test_email_with_surrogate_or_invisible_characters_is_400_not_500(
    harness: _Harness, bad: str
) -> None:
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body(email=bad))
    assert response.status_code == 400
    assert response.json()["code"] == "users.email_invalid"
    assert harness.engine.calls == []


async def test_unique_violation_on_the_email_index_is_409(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    harness.engine.fail_with = IntegrityError(
        "UPDATE app_user SET email = $1", {"email": _NEW_EMAIL},
        Exception('duplicate key value violates unique constraint "ux_app_user_email"'),
    )
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body())
    assert response.status_code == 409
    assert response.json()["code"] == "users.email_taken"
    assert harness.recorded == []
    assert _NEW_EMAIL not in response.text and _NEW_EMAIL not in caplog.text


async def test_other_integrity_error_is_503_not_409(harness: _Harness) -> None:
    harness.engine.fail_with = IntegrityError(
        "UPDATE app_user", {"email": _NEW_EMAIL}, Exception('violates check constraint "ck_other"')
    )
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body())
    assert response.status_code == 503


async def test_rate_limit_per_account_returns_429_before_verifying(harness: _Harness) -> None:
    async with harness.client(limit=2) as http:
        codes = [
            (await http.patch(ME_EMAIL_PATH, json=_body(current="nope"))).status_code for _ in range(3)
        ]
    assert codes == [403, 403, 429]
    assert len(harness.hasher.verify_calls) == 2


async def test_database_down_is_503_without_leaking_values(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    harness.engine.fail_with = OperationalError(
        "UPDATE app_user SET email = $1", {"email": _NEW_EMAIL}, Exception("connection refused")
    )
    async with harness.client() as http:
        response = await http.patch(ME_EMAIL_PATH, json=_body())
    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    for secret in (_NEW_EMAIL, "old-password"):
        assert secret not in response.text and secret not in caplog.text
