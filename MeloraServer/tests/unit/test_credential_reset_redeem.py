"""M24a-4 S2: `POST /auth/credential-reset/redeem` sin base (motor doble que registra sentencias).

La integración (filas reales, bloqueos reales) es una pieza aparte.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.audit.entry import AuditAction
from melora.identity import credential_reset_redeem as module
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.redeem_code import code_hash, format_code, generate_code
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.auth_credential_reset import build_auth_credential_reset_router

NOW = datetime(2026, 11, 8, 9, 0, 0, tzinfo=timezone.utc)
ISSUER_ID = uuid.UUID(int=5)
TARGET_ID = uuid.UUID(int=2)
RESET_ID = uuid.UUID(int=77)
STRONG_PASSWORD = "Zorro-violeta-77-Nube"
NEW_HASH = "hash-nuevo"


def _user(user_id: uuid.UUID, role: Role, status: str = "active") -> dict:
    return {"id": user_id, "role": role.value, "status": status, "display_name": f"U{user_id.int}"}


class _Result:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = rows or []

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict | None:
        return self._rows[0] if self._rows else None

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._rows)


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        yield self

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        engine = self._engine
        if engine.down:
            raise OperationalError("SELECT", {}, OSError("caida"))
        engine.calls.append((statement, params))
        if statement is module._SELECT_REDEEMABLE_SQL:
            token = engine.token
            redeemable = (
                token["revoked_at"] is None and token["used_at"] is None and token["live"]
                and params["token_hash"] == engine.expected_hash
            )
            if not redeemable:
                return _Result()
            return _Result([{"id": RESET_ID, "user_id": TARGET_ID, "created_by_user_id": engine.issuer_id}])
        if statement is module._LOCK_USER_SQL:
            row = engine.users.get(params["user_id"])
            return _Result([row] if row else [])
        if statement is module._LOCK_RESET_SQL:
            token = engine.token
            return _Result(
                [{**token, "user_id": TARGET_ID, "created_by_user_id": engine.issuer_id}]
            )
        if statement is module._CONSUME_RESET_SQL:
            return _Result([{"id": RESET_ID}])
        if statement is module._REVOKE_SESSIONS_SQL:
            return _Result([{"id": sid} for sid in engine.sessions])
        return _Result()


class _Engine:
    def __init__(self, users: list[dict], expected_hash: bytes) -> None:
        self.calls: list[tuple[object, dict | None]] = []
        self.down = False
        self.users = {user["id"]: user for user in users}
        self.expected_hash = expected_hash
        self.issuer_id = ISSUER_ID
        self.token = {"revoked_at": None, "used_at": None, "live": True}
        self.sessions = [uuid.UUID(int=900), uuid.UUID(int=901)]

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)

    def statements(self) -> list[object]:
        return [sql for sql, _ in self.calls]

    def params_of(self, statement: object) -> list[dict]:
        return [p for sql, p in self.calls if sql is statement]  # type: ignore[misc]


class _Store:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self.permissions = permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=self.permissions, version=1)


class _Hasher:
    def __init__(self) -> None:
        self.calls = 0
        self.on_hash = None  # type: ignore[assignment]

    async def hash(self, password: str) -> str:
        self.calls += 1
        if self.on_hash is not None:
            self.on_hash()
        return NEW_HASH


class _Harness:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        issuer: dict | None = None,
        target: dict | None = None,
        issuer_permissions: frozenset[Permission] | None = None,
    ) -> None:
        self.normalized = generate_code()
        issuer = issuer if issuer is not None else _user(ISSUER_ID, Role.ADMIN)
        target = target if target is not None else _user(TARGET_ID, Role.LISTENER)
        self.engine = _Engine([issuer, target], code_hash(self.normalized))
        self.hasher = _Hasher()
        self.recorded: list[object] = []
        self.staged: list[tuple[str, dict, uuid.UUID]] = []
        self.notified: list[tuple[uuid.UUID, list[uuid.UUID], str]] = []
        self.flushes = 0
        self.stage_fails = False
        self.order: list[str] = []

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.order.append("audit")
            self.recorded.append(entry)

        async def fake_stage(connection, kind, payload, user_id=None):  # type: ignore[no-untyped-def]
            self.order.append("stage")
            if self.stage_fails:
                raise OperationalError("INSERT", {}, OSError("diario"))
            self.staged.append((kind, dict(payload), user_id))
            return 1

        async def fake_notify(connection, user_id, session_ids, reason):  # type: ignore[no-untyped-def]
            self.notified.append((user_id, list(session_ids), reason))

        async def flush() -> int:
            self.flushes += 1
            return 0

        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(module, "stage", fake_stage)
        monkeypatch.setattr(module, "notify_sessions_revoked", fake_notify)

        permissions = (
            issuer_permissions if issuer_permissions is not None else frozenset(ROLE_PACKAGES[Role.ADMIN])
        )
        service = module.CredentialResetRedeemService(
            engine=self.engine,  # type: ignore[arg-type]
            permission_store=_Store(permissions),  # type: ignore[arg-type]
            hasher=self.hasher,  # type: ignore[arg-type]
            instance_name="Casa",
            journal_preflight=lambda: None,
            journal_flush=flush,
            clock=lambda: NOW,
        )
        app = FastAPI()
        app.include_router(build_auth_credential_reset_router(service))
        install_error_handlers(app)
        self.app = app

    async def post(self, code: str | None = None, password: str = STRONG_PASSWORD) -> httpx.Response:
        payload = {"code": code if code is not None else format_code(self.normalized), "new_password": password}
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            return await client.post("/api/v1/auth/credential-reset/redeem", json=payload)


def _assert_generic(response: httpx.Response) -> None:
    assert response.status_code == 400
    assert response.json()["code"] == "auth.reset_invalid"
    assert response.headers["cache-control"] == "no-store"


def _assert_untouched(harness: _Harness) -> None:
    assert module._UPDATE_PASSWORD_SQL not in harness.engine.statements()
    assert harness.recorded == [] and harness.staged == [] and harness.notified == []
    assert harness.flushes == 0


async def test_success_changes_the_hash_consumes_the_token_and_closes_every_session(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    harness = _Harness(monkeypatch)
    caplog.set_level(logging.DEBUG)

    response = await harness.post()

    assert response.status_code == 204
    assert response.headers["cache-control"] == "no-store"
    assert response.content == b""
    assert "set-cookie" not in response.headers
    [update] = harness.engine.params_of(module._UPDATE_PASSWORD_SQL)
    assert update["password_hash"] == NEW_HASH and update["user_id"] == TARGET_ID
    [consume] = harness.engine.params_of(module._CONSUME_RESET_SQL)
    assert consume["reset_id"] == RESET_ID and consume["now"] == NOW
    [revoke_sessions] = harness.engine.params_of(module._REVOKE_SESSIONS_SQL)
    assert revoke_sessions["user_id"] == TARGET_ID
    assert module._REVOKE_REFRESH_TOKENS_SQL in harness.engine.statements()
    assert harness.notified == [(TARGET_ID, harness.engine.sessions, module.REVOKE_REASON_PASSWORD_CHANGED)]
    [entry] = harness.recorded
    assert entry.action is AuditAction.USERS_CREDENTIAL_RESET_REDEEMED  # type: ignore[attr-defined]
    assert entry.target_user.user_id == TARGET_ID  # type: ignore[attr-defined]
    assert harness.staged == [("credential_changed", {"via": "admin_reset"}, TARGET_ID)]
    assert harness.flushes == 1
    assert harness.hasher.calls == 1
    logged = caplog.text + repr(entry)
    assert STRONG_PASSWORD not in logged and harness.normalized not in logged and NEW_HASH not in logged


@pytest.mark.parametrize("case", ["unknown", "revoked", "used", "expired", "weak", "garbage"])
async def test_phase_one_failures_are_generic_and_never_run_argon2(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    harness = _Harness(monkeypatch)
    code = None
    password = STRONG_PASSWORD
    if case == "unknown":
        code = format_code(generate_code())
    elif case == "revoked":
        harness.engine.token["revoked_at"] = NOW
    elif case == "used":
        harness.engine.token["used_at"] = NOW
    elif case == "expired":
        harness.engine.token["live"] = False
    elif case == "weak":
        password = "corta"
    else:
        code = "!!"

    response = await harness.post(code=code, password=password)

    _assert_generic(response)
    assert harness.hasher.calls == 0
    assert module._LOCK_USER_SQL not in harness.engine.statements()
    _assert_untouched(harness)


@pytest.mark.parametrize(
    "case",
    [
        "issuer_demoted",
        "issuer_without_manage",
        "issuer_disabled",
        "target_promoted_to_admin",
        "target_disabled",
        "target_is_owner",
        "token_revoked_between_phases",
        "token_expired_between_phases",
    ],
)
async def test_revalidation_under_lock_turns_into_the_generic_answer(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    issuer = _user(ISSUER_ID, Role.ADMIN)
    target = _user(TARGET_ID, Role.LISTENER)
    permissions = None
    if case == "issuer_demoted":
        issuer = _user(ISSUER_ID, Role.LISTENER)
        permissions = frozenset(ROLE_PACKAGES[Role.LISTENER])  # el permiso efectivo sigue al rol actual
    elif case == "issuer_without_manage":
        permissions = frozenset(ROLE_PACKAGES[Role.ADMIN]) - {Permission.USERS_MANAGE}
    elif case == "issuer_disabled":
        issuer = _user(ISSUER_ID, Role.ADMIN, "disabled")
    elif case == "target_promoted_to_admin":
        target = _user(TARGET_ID, Role.ADMIN)
    elif case == "target_disabled":
        target = _user(TARGET_ID, Role.LISTENER, "disabled")
    elif case == "target_is_owner":
        target = _user(TARGET_ID, Role.OWNER)
        issuer = _user(ISSUER_ID, Role.OWNER)
    harness = _Harness(monkeypatch, issuer=issuer, target=target, issuer_permissions=permissions)
    if case == "token_revoked_between_phases":
        harness.hasher.on_hash = lambda: harness.engine.token.update(revoked_at=NOW)
    elif case == "token_expired_between_phases":
        harness.hasher.on_hash = lambda: harness.engine.token.update(live=False)

    response = await harness.post()

    _assert_generic(response)
    assert harness.hasher.calls == 1  # la fase 1 pasó: el hash se calculó y se descarta
    assert module._LOCK_USER_SQL in harness.engine.statements()
    _assert_untouched(harness)
    assert module._CONSUME_RESET_SQL not in harness.engine.statements()


async def test_locks_follow_id_order_then_token_then_journal_last(monkeypatch: pytest.MonkeyPatch) -> None:
    # El emisor (id 5) tiene un id mayor que el objetivo (id 2): el orden es por id, no por papel.
    harness = _Harness(monkeypatch)

    response = await harness.post()

    assert response.status_code == 204
    locks = [
        (sql, params) for sql, params in harness.engine.calls
        if sql in (module._LOCK_USER_SQL, module._LOCK_RESET_SQL)
    ]
    assert [sql for sql, _ in locks] == [module._LOCK_USER_SQL, module._LOCK_USER_SQL, module._LOCK_RESET_SQL]
    assert [params["user_id"] for _, params in locks[:2]] == [TARGET_ID, ISSUER_ID]
    assert harness.order == ["audit", "stage"]


async def test_lock_order_is_by_id_also_when_the_issuer_has_the_lower_id(monkeypatch: pytest.MonkeyPatch) -> None:
    low_issuer = uuid.UUID(int=1)
    harness = _Harness(monkeypatch, issuer=_user(low_issuer, Role.ADMIN))
    harness.engine.issuer_id = low_issuer

    response = await harness.post()

    assert response.status_code == 204
    user_locks = [p["user_id"] for p in harness.engine.params_of(module._LOCK_USER_SQL)]
    assert user_locks == [low_issuer, TARGET_ID]


async def test_an_unwritable_journal_rolls_back_and_answers_503(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    harness.stage_fails = True

    response = await harness.post()

    assert response.status_code == 503
    assert harness.flushes == 0


async def test_a_database_outage_answers_503_without_leaking_details(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    harness.engine.down = True

    response = await harness.post()

    assert response.status_code == 503
    assert STRONG_PASSWORD not in response.text and harness.normalized not in response.text


async def test_the_body_rejects_unknown_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    transport = httpx.ASGITransport(app=harness.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        response = await client.post(
            "/api/v1/auth/credential-reset/redeem",
            json={"code": format_code(harness.normalized), "new_password": STRONG_PASSWORD, "extra": 1},
        )

    assert response.status_code == 422
    assert harness.hasher.calls == 0
