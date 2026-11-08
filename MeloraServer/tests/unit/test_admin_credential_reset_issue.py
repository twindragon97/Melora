"""M24a-4 S1b: `POST /admin/users/{id}/credential-reset` sin base (motor doble que registra sentencias).

La integración (fila real, índice único parcial, auditoría real) es una pieza aparte.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.audit.entry import AuditAction, AuditActor
from melora.identity import credential_reset_issue as module
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Role
from melora.identity.redeem_code import CODE_LENGTH, code_hash, normalize_code
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.admin_credential_reset import build_admin_credential_reset_router
from melora.platform.security_journal.writer import JournalUnavailable, KindClass

NOW = datetime(2026, 11, 8, 9, 0, 0, tzinfo=timezone.utc)
# Lo que devuelve `RETURNING expires_at`: el reloj de la base, distinto a propósito del de la aplicación.
DB_EXPIRES_AT = datetime(2026, 11, 9, 9, 0, 7, tzinfo=timezone.utc)
ACTOR_ID = uuid.UUID(int=1)
TARGET_ID = uuid.UUID(int=2)
SESSION_ID = uuid.UUID(int=99)
GOOD_BASE = "https://music.example.org"


def _user(user_id: uuid.UUID, role: Role, status: str = "active") -> dict:
    return {"id": user_id, "role": role.value, "status": status, "display_name": f"U{user_id.int}"}


class _Result:
    def __init__(self, row: dict | None = None) -> None:
        self._row = row

    def scalar_one(self) -> datetime:
        return DB_EXPIRES_AT

    def mappings(self) -> "_Result":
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
        if self._engine.down:
            raise OperationalError("INSERT", {}, OSError("caida"))
        self._engine.calls.append((statement, params))
        if statement is module._LOCK_USER_SQL:
            return _Result(self._engine.users.get(params["user_id"]))
        return _Result()


class _Engine:
    def __init__(self, users: list[dict]) -> None:
        self.calls: list[tuple[object, dict | None]] = []
        self.down = False
        self.users = {user["id"]: user for user in users}

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)

    def statements(self) -> list[object]:
        return [sql for sql, _ in self.calls]

    def params_of(self, statement: object) -> list[dict]:
        return [p for sql, p in self.calls if sql is statement]  # type: ignore[misc]


class _Store:
    def __init__(self, role: Role) -> None:
        self._role = role

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=ROLE_PACKAGES[self._role], version=1)


class _Harness:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        actor_role: Role,
        target: dict | None,
        *,
        public_url: str | None = None,
        fresh_reauth: bool = True,
        ttl_hours: int = 24,
    ) -> None:
        users = [_user(ACTOR_ID, actor_role)]
        if target is not None:
            users.append(target)
        self.engine = _Engine(users)
        self.journal_down = False
        self.journal_classes: list[KindClass] = []
        self.recorded: list[object] = []

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.recorded.append(entry)

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            return AuditActor.user(user_id=user_id, display_name="Actor", role=actor_role, session_id=session_id)

        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)

        def preflight(klass: KindClass) -> Exception | None:
            self.journal_classes.append(klass)
            if self.journal_down:
                raise JournalUnavailable("diario no escribible")
            return None

        service = module.CredentialResetIssueService(
            engine=self.engine,  # type: ignore[arg-type]
            permission_store=_Store(actor_role),  # type: ignore[arg-type]
            journal_preflight=preflight,
            public_url=lambda: public_url,
            ttl_hours=ttl_hours,
        )
        app = FastAPI()
        app.include_router(build_admin_credential_reset_router(service))
        app.state.permission_store = _Store(actor_role)
        now = datetime.now(timezone.utc)
        session = AuthenticatedSession(
            user_id=ACTOR_ID,
            session_id=SESSION_ID,
            role=actor_role.value,
            remember_device=False,
            access_token_expires_at=now + timedelta(hours=1),
            reauth_at=now if fresh_reauth else now - timedelta(hours=1),
        )
        app.dependency_overrides[require_session] = lambda: session
        install_error_handlers(app)
        self.app = app

    async def post(self, user_id: object = TARGET_ID, **body: object) -> httpx.Response:
        payload = {"client_base_url": GOOD_BASE, **body}
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            return await client.post(f"/api/v1/admin/users/{user_id}/credential-reset", json=payload)


async def test_admin_issues_a_reset_for_a_listener_with_the_exact_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _user(TARGET_ID, Role.LISTENER))

    response = await harness.post()

    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"link", "code", "expires_at", "link_uses_public_url"}
    assert body["link_uses_public_url"] is False
    assert body["expires_at"] == DB_EXPIRES_AT.isoformat()
    assert body["link"] == f"{GOOD_BASE}/reset#{body['code']}"
    normalized = normalize_code(body["code"])
    assert normalized is not None and len(normalized) == CODE_LENGTH

    [row] = harness.engine.params_of(module._INSERT_RESET_SQL)
    assert row["user_id"] == TARGET_ID
    assert row["created_by_user_id"] == ACTOR_ID
    assert row["token_hash"] == code_hash(normalized)
    assert row["ttl_hours"] == 24
    assert "created_at" not in row and "expires_at" not in row  # los pone la base
    assert row["link_base_url"] == GOOD_BASE
    assert harness.journal_classes == [KindClass.EXPANSIVE]


async def test_the_ttl_is_configurable_and_public_url_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(
        monkeypatch, Role.OWNER, _user(TARGET_ID, Role.ADMIN), public_url="https://pub.example.net/melora", ttl_hours=2
    )

    response = await harness.post(client_base_url="basura://???")

    assert response.status_code == 201
    body = response.json()
    assert harness.engine.params_of(module._INSERT_RESET_SQL)[0]["ttl_hours"] == 2
    assert body["link_uses_public_url"] is True
    assert body["link"] == f"https://pub.example.net/melora/reset#{body['code']}"


@pytest.mark.parametrize(
    ("actor_role", "target", "status", "code"),
    [
        (Role.ADMIN, _user(ACTOR_ID, Role.ADMIN), 403, "users.target_is_self"),
        (Role.ADMIN, _user(TARGET_ID, Role.OWNER), 403, "users.target_is_owner"),
        (Role.OWNER, _user(TARGET_ID, Role.OWNER), 403, "users.target_is_owner"),
        (Role.ADMIN, _user(TARGET_ID, Role.ADMIN), 403, "users.target_is_peer_admin"),
        (Role.ADMIN, _user(TARGET_ID, Role.LISTENER, "disabled"), 409, "users.target_disabled"),
    ],
)
async def test_each_target_rule_denies_with_its_code_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, actor_role: Role, target: dict, status: int, code: str
) -> None:
    harness = _Harness(monkeypatch, actor_role, target)

    response = await harness.post(user_id=target["id"])

    assert response.status_code == status
    assert response.json()["code"] == code
    assert harness.engine.params_of(module._INSERT_RESET_SQL) == []
    assert harness.engine.params_of(module._REVOKE_PREVIOUS_SQL) == []
    assert harness.recorded == []


async def test_a_missing_target_and_a_malformed_id_are_the_same_404(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, None)

    missing = await harness.post()
    malformed = await harness.post(user_id="no-es-uuid")

    assert missing.status_code == malformed.status_code == 404
    assert missing.json()["code"] == malformed.json()["code"] == "users.not_found"
    assert harness.engine.params_of(module._INSERT_RESET_SQL) == []


async def test_a_listener_without_users_manage_is_403_permission_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.LISTENER, _user(TARGET_ID, Role.LISTENER))

    response = await harness.post()

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert harness.engine.calls == []


async def test_without_a_recent_reauth_it_is_403_reauth_required(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _user(TARGET_ID, Role.LISTENER), fresh_reauth=False)

    response = await harness.post()

    assert response.status_code == 403
    assert response.json()["code"] == "auth.reauth_required"
    assert harness.engine.calls == []


async def test_issuing_twice_revokes_the_previous_token_before_inserting(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _user(TARGET_ID, Role.LISTENER))

    first = await harness.post()
    second = await harness.post()

    assert first.status_code == second.status_code == 201
    assert first.json()["code"] != second.json()["code"]
    statements = [s for s in harness.engine.statements() if s in (module._REVOKE_PREVIOUS_SQL, module._INSERT_RESET_SQL)]
    assert statements == [
        module._REVOKE_PREVIOUS_SQL,
        module._INSERT_RESET_SQL,
        module._REVOKE_PREVIOUS_SQL,
        module._INSERT_RESET_SQL,
    ]
    assert all(p == {"user_id": TARGET_ID} for p in harness.engine.params_of(module._REVOKE_PREVIOUS_SQL))


def test_the_database_clock_sets_created_at_and_expires_at_and_the_row_is_returned() -> None:
    sql = str(module._INSERT_RESET_SQL)
    assert "now() + make_interval(hours => :ttl_hours)" in sql
    assert "RETURNING expires_at" in sql
    assert ":created_at" not in sql and ":expires_at" not in sql
    assert ":now" not in str(module._REVOKE_PREVIOUS_SQL)


async def test_the_locks_are_taken_in_id_order(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _user(TARGET_ID, Role.LISTENER))

    await harness.post()

    assert [p["user_id"] for p in harness.engine.params_of(module._LOCK_USER_SQL)] == sorted([ACTOR_ID, TARGET_ID])


async def test_journal_down_is_503_and_touches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _user(TARGET_ID, Role.LISTENER))
    harness.journal_down = True

    response = await harness.post()

    assert response.status_code == 503
    assert response.json()["code"] == "journal.unavailable"
    assert harness.engine.calls == []
    assert harness.recorded == []


async def test_database_down_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _user(TARGET_ID, Role.LISTENER))
    harness.engine.down = True

    response = await harness.post()

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"


async def test_an_invalid_client_base_without_public_url_is_400(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _user(TARGET_ID, Role.LISTENER))

    response = await harness.post(client_base_url="http://example.com/algo?x=1")

    assert response.status_code == 400
    assert response.json()["code"] == "credential_reset.base_url_invalid"
    assert harness.engine.calls == []


async def test_the_audit_entry_names_the_target_and_never_the_code(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _user(TARGET_ID, Role.LISTENER))

    with caplog.at_level(logging.DEBUG):
        response = await harness.post()

    body = response.json()
    [entry] = harness.recorded
    assert entry.action is AuditAction.USERS_CREDENTIAL_RESET_ISSUED  # type: ignore[attr-defined]
    assert entry.actor.user_id == ACTOR_ID  # type: ignore[attr-defined]
    assert entry.target_user.user_id == TARGET_ID  # type: ignore[attr-defined]

    normalized = normalize_code(body["code"])
    assert normalized is not None
    audited = repr(entry)
    for secret in (body["code"], normalized, code_hash(normalized).hex(), body["link"]):
        assert secret not in audited
        assert secret not in caplog.text
    assert repr(code_hash(normalized)) not in audited
