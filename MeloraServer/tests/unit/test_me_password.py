"""`POST /me/password` (M24a S7) sin base: motor doble que registra sentencias y colaboradores falsos.

La integración extremo a extremo (sesiones reales, `reauth_at`, auditoría, línea del diario) es I3.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI

from melora.identity import password_change as module
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.me_password import ME_PASSWORD_PATH, build_me_password_router
from melora.platform.security_journal.writer import JournalUnavailable

_USER_ID = uuid.uuid4()
_SESSION_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=_SESSION_ID, role="listener", remember_device=False
)
_OLD_HASH = "hash-of-old"
_GOOD_NEW = "correct horse battery staple"


class _Rows:
    def __init__(self, row: dict | None, rowcount: int = 1) -> None:
        self._row = row
        self.rowcount = rowcount

    def mappings(self) -> "_Rows":
        return self

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(())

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
        self.locked_row: dict | None = None  # lo que ve el FOR UPDATE si difiere de la verificación
        self.stamped_rows = 1

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)

    def statements(self) -> list[object]:
        return [statement for statement, _ in self.calls]


class _Hasher:
    """Dobles de Argon2: `old-password` es la actual; cuenta cuántas veces se calcula un hash."""

    def __init__(self) -> None:
        self.hash_calls: list[str] = []
        self.verify_calls: list[str] = []

    def hash_sync(self, password: str) -> str:
        return "decoy"

    async def hash(self, password: str) -> str:
        self.hash_calls.append(password)
        return "hash-of-new"

    async def verify(self, password: str, stored_hash: str) -> bool:
        self.verify_calls.append(password)
        return password == "old-password" and stored_hash == _OLD_HASH


class _Journal:
    def __init__(self) -> None:
        self.preflight_failure: Exception | None = None
        self.flushes = 0
        self.flush_fails = False

    def preflight(self) -> Exception | None:
        return self.preflight_failure

    async def flush(self) -> None:
        self.flushes += 1
        if self.flush_fails:
            raise OSError("disco lleno")


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.engine = _Engine()
        self.hasher = _Hasher()
        self.journal = _Journal()
        self.staged: list[tuple[str, dict, uuid.UUID | None]] = []
        self.recorded: list[object] = []
        self.order: list[str] = []

        async def fake_stage(connection, kind, payload, user_id=None, **_):  # type: ignore[no-untyped-def]
            self.order.append("stage")
            self.staged.append((kind, dict(payload), user_id))

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.order.append("record")
            self.recorded.append(entry)

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            from melora.audit.entry import AuditActor
            from melora.identity.permissions import Role

            return AuditActor.user(
                user_id=user_id, display_name="Ana", role=Role.LISTENER, session_id=session_id
            )

        monkeypatch.setattr(module, "stage", fake_stage)
        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)
        self.service = module.PasswordChangeService(
            engine=self.engine,  # type: ignore[arg-type]
            hasher=self.hasher,  # type: ignore[arg-type]
            instance_name="my-instance",
            journal_preflight=self.journal.preflight,
            journal_flush=self.journal.flush,
        )

    def client(self, limit: int = 100) -> httpx.AsyncClient:
        app = FastAPI()
        app.include_router(
            build_me_password_router(
                self.service, RefreshSessionRateLimiter(limit_per_minute=limit)
            )
        )
        app.dependency_overrides[require_session] = lambda: _SESSION
        install_error_handlers(app)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    def writes(self) -> list[object]:
        return [s for s in self.engine.statements() if s is not module._SELECT_PASSWORD_HASH_SQL]


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> _Harness:
    return _Harness(monkeypatch)


def _body(current: str = "old-password", new: str = _GOOD_NEW) -> dict[str, str]:
    return {"current_password": current, "new_password": new}


async def test_wrong_current_password_is_403_and_changes_and_revokes_nothing(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.post(ME_PASSWORD_PATH, json=_body(current="nope"))
    assert response.status_code == 403
    assert response.json()["code"] == "auth.invalid_current_password"
    assert harness.writes() == []
    assert harness.hasher.hash_calls == []
    assert harness.staged == [] and harness.recorded == []
    assert harness.journal.flushes == 0


async def test_policy_violation_is_400_and_never_runs_argon2(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.post(ME_PASSWORD_PATH, json=_body(new="short"))
    assert response.status_code == 400
    assert response.json()["code"] == "auth.password_policy"
    assert harness.hasher.hash_calls == []
    assert harness.hasher.verify_calls == []
    assert harness.engine.calls == []


async def test_new_password_equal_to_current_is_400_policy_and_writes_nothing(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.post(ME_PASSWORD_PATH, json=_body(new="old-password"))
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "auth.password_policy"
    assert body["detail"] == module.NEW_PASSWORD_SAME_AS_CURRENT_REASON
    assert "old-password" not in response.text
    # Ni hash nuevo, ni `UPDATE` (que es lo que fija `credential_state = 'ok'`), ni sesiones, ni diario.
    assert harness.writes() == []
    assert harness.hasher.hash_calls == []
    assert harness.staged == [] and harness.recorded == []
    assert harness.journal.flushes == 0


async def test_different_new_password_still_changes_it_and_clears_credential_state(
    harness: _Harness,
) -> None:
    async with harness.client() as http:
        response = await http.post(ME_PASSWORD_PATH, json=_body())
    assert response.status_code == 204
    update = next(p for s, p in harness.engine.calls if s is module._UPDATE_PASSWORD_SQL)
    assert update["password_hash"] == "hash-of-new"
    assert "credential_state = 'ok'" in str(module._UPDATE_PASSWORD_SQL)


async def test_lone_surrogate_in_current_password_is_422_and_never_reaches_the_hasher(
    harness: _Harness,
) -> None:
    # Medido: pydantic rechaza el sustituto suelto en un `str` con restricciones. JSON ya escapado: httpx no
    # codifica sustitutos.
    raw =('{"current_password": "old-\\ud800-password", "new_password": "' + _GOOD_NEW + '"}').encode("ascii")
    async with harness.client() as http:
        response = await http.post(
            ME_PASSWORD_PATH, content=raw, headers={"content-type": "application/json"}
        )
    assert response.status_code == 422
    assert harness.hasher.verify_calls == []
    assert harness.engine.calls == []


async def test_lone_surrogate_in_new_password_is_400_policy_not_500(harness: _Harness) -> None:
    raw = ('{"current_password": "old-password", "new_password": "valid-prefix-\\ud800-suffix"}').encode("ascii")
    async with harness.client() as http:
        response = await http.post(
            ME_PASSWORD_PATH, content=raw, headers={"content-type": "application/json"}
        )
    assert response.status_code == 400
    assert response.json()["code"] == "auth.password_policy"
    assert harness.hasher.hash_calls == []
    assert harness.engine.calls == []


async def test_success_revokes_other_sessions_but_not_the_current_one(harness: _Harness) -> None:
    async with harness.client() as http:
        response = await http.post(ME_PASSWORD_PATH, json=_body())
    assert response.status_code == 204
    assert response.headers["cache-control"] == "no-store"
    revoke_calls = [
        params
        for statement, params in harness.engine.calls
        if statement in (module._REVOKE_OTHER_SESSIONS_SQL, module._REVOKE_OTHER_REFRESH_TOKENS_SQL)
    ]
    assert len(revoke_calls) == 2
    for params in revoke_calls:
        assert params["user_id"] == _USER_ID
        assert params["session_id"] == _SESSION_ID
        assert params["reason"] == module.REVOKE_REASON_PASSWORD_CHANGED
    # La consulta excluye la sesión actual por construcción.
    assert "id != :session_id" in str(module._REVOKE_OTHER_SESSIONS_SQL)
    assert "id != :session_id" in str(module._REVOKE_OTHER_REFRESH_TOKENS_SQL)
    update = next(p for s, p in harness.engine.calls if s is module._UPDATE_PASSWORD_SQL)
    assert update["password_hash"] == "hash-of-new"


async def test_success_stamps_reauth_at_of_the_current_session(harness: _Harness) -> None:
    async with harness.client() as http:
        await http.post(ME_PASSWORD_PATH, json=_body())
    stamp = [p for s, p in harness.engine.calls if s is module._STAMP_REAUTH_SQL]
    assert len(stamp) == 1
    assert stamp[0]["session_id"] == _SESSION_ID and stamp[0]["user_id"] == _USER_ID


async def test_success_stages_credential_changed_via_self_last_and_flushes_after(
    harness: _Harness,
) -> None:
    async with harness.client() as http:
        await http.post(ME_PASSWORD_PATH, json=_body())
    assert harness.staged == [("credential_changed", {"via": "self"}, _USER_ID)]
    assert harness.order == ["record", "stage"]
    assert harness.journal.flushes == 1
    entry = harness.recorded[0]
    assert entry.action.value == "users.password.changed"
    assert entry.change_summary.as_json() == {"field": "password", "changed": True}


async def test_failed_preflight_still_changes_the_password(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.journal.preflight_failure = JournalUnavailable("diario no escribible (PermissionError)")
    async with harness.client() as http:
        response = await http.post(ME_PASSWORD_PATH, json=_body())
    assert response.status_code == 204
    assert harness.staged  # sigue y deja la linea pendiente
    assert any("diario no disponible" in record.getMessage() for record in caplog.records)


async def test_failed_flush_does_not_fail_the_request(harness: _Harness) -> None:
    harness.journal.flush_fails = True
    async with harness.client() as http:
        response = await http.post(ME_PASSWORD_PATH, json=_body())
    assert response.status_code == 204


async def test_password_changed_between_verification_and_lock_is_rejected(harness: _Harness) -> None:
    harness.engine.locked_row = {"password_hash": "someone-else-changed-it", "status": "active"}
    async with harness.client() as http:
        response = await http.post(ME_PASSWORD_PATH, json=_body())
    assert response.status_code == 403
    assert module._UPDATE_PASSWORD_SQL not in harness.engine.statements()
    assert harness.staged == []


async def test_session_revoked_meanwhile_rolls_back_as_403(harness: _Harness) -> None:
    harness.engine.stamped_rows = 0
    async with harness.client() as http:
        response = await http.post(ME_PASSWORD_PATH, json=_body())
    assert response.status_code == 403
    assert harness.staged == []
    assert harness.journal.flushes == 0


async def test_rate_limit_per_account_returns_429_before_verifying(harness: _Harness) -> None:
    async with harness.client(limit=2) as http:
        first = await http.post(ME_PASSWORD_PATH, json=_body(current="nope"))
        second = await http.post(ME_PASSWORD_PATH, json=_body(current="nope"))
        third = await http.post(ME_PASSWORD_PATH, json=_body(current="nope"))
    assert [first.status_code, second.status_code, third.status_code] == [403, 403, 429]
    assert third.headers["retry-after"]
    assert len(harness.hasher.verify_calls) == 2


async def test_no_password_appears_in_the_responses_or_logs(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    async with harness.client() as http:
        wrong = await http.post(ME_PASSWORD_PATH, json=_body(current="nope-secret"))
        right = await http.post(ME_PASSWORD_PATH, json=_body())
    for secret in ("nope-secret", "old-password", _GOOD_NEW, "hash-of-new"):
        assert secret not in wrong.text and secret not in right.text
        assert secret not in caplog.text
