"""M24a-3 S3a: `POST /admin/invitations` sin base (motor doble que registra sentencias).

La integración (fila real, auditoría real) es una pieza aparte.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.audit.entry import AuditAction, AuditActor, AuditResourceType
from melora.identity import invitation_create as module
from melora.identity.invitation_manage import InvitationManageService
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.redeem_code import code_hash, normalize_code
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.admin_invitations import build_admin_invitations_router
from melora.platform.security_journal.writer import JournalUnavailable, KindClass

NOW = datetime(2026, 11, 7, 9, 0, 0, tzinfo=timezone.utc)
ACTOR_ID = uuid.UUID(int=1)
SESSION_ID = uuid.UUID(int=99)
GOOD_BASE = "https://music.example.org"


class _Result:
    def __init__(self, row: dict | None = None) -> None:
        self._row = row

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
        if statement is module._SELECT_ISSUER_SQL:
            return _Result({"role": self._engine.issuer_role.value, "status": self._engine.issuer_status})
        return _Result()


class _Engine:
    def __init__(self, issuer_role: Role) -> None:
        self.calls: list[tuple[object, dict | None]] = []
        self.down = False
        self.issuer_role = issuer_role
        self.issuer_status = "active"

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)

    def inserts(self) -> list[dict]:
        return [p for sql, p in self.calls if sql is module._INSERT_INVITATION_SQL]  # type: ignore[misc]


class _Store:
    def __init__(self, role: Role, *, permissions: frozenset | None = None) -> None:
        self._role = role
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        permissions = self._permissions if self._permissions is not None else ROLE_PACKAGES[self._role]
        return EffectivePermissions(permissions=permissions, version=1)


class _Harness:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        role: Role,
        *,
        public_url: str | None = None,
        permissions: frozenset | None = None,
        service_permissions: frozenset | None = None,
    ) -> None:
        self.engine = _Engine(role)
        self.journal_down = False
        self.journal_classes: list[KindClass] = []
        self.recorded: list[object] = []

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.recorded.append(entry)

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            return AuditActor.user(user_id=user_id, display_name="Actor", role=role, session_id=session_id)

        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)

        def preflight(klass: KindClass) -> Exception | None:
            self.journal_classes.append(klass)
            if self.journal_down:
                raise JournalUnavailable("diario no escribible")
            return None

        service = module.InvitationCreateService(
            engine=self.engine,  # type: ignore[arg-type]
            # Lo que la transacción ve del emisor; la ruta usa `store` (la comprobación previa, fuera de ella).
            permission_store=_Store(role, permissions=service_permissions),  # type: ignore[arg-type]
            journal_preflight=preflight,
            public_url=lambda: public_url,
            clock=lambda: NOW,
        )
        store = _Store(role, permissions=permissions)
        app = FastAPI()
        app.include_router(build_admin_invitations_router(service, InvitationManageService(engine=self.engine)))  # type: ignore[arg-type]
        app.state.permission_store = store
        session = AuthenticatedSession(
            user_id=ACTOR_ID,
            session_id=SESSION_ID,
            role=role.value,
            remember_device=False,
            access_token_expires_at=NOW + timedelta(hours=1),
        )
        app.dependency_overrides[require_session] = lambda: session
        install_error_handlers(app)
        self.app = app

    async def post(self, **body: object) -> httpx.Response:
        payload = {"role": "listener", "expires_in_days": 7, "client_base_url": GOOD_BASE, **body}
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            return await client.post("/api/v1/admin/invitations", json=payload)


async def test_admin_creates_a_listener_invitation_with_the_exact_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)

    response = await harness.post()

    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"id", "code", "link", "expires_at", "role", "link_uses_public_url"}
    assert body["role"] == "listener"
    assert body["link_uses_public_url"] is False
    assert body["expires_at"] == (NOW + timedelta(days=7)).isoformat()
    assert body["code"].count("-") > 0 and body["code"] == body["code"].upper()
    assert body["link"] == f"{GOOD_BASE}/invite/{body['code']}"

    [row] = harness.engine.inserts()
    assert str(row["id"]) == body["id"]
    assert row["code_hash"] == code_hash(normalize_code(body["code"]))  # type: ignore[arg-type]
    assert row["offered_role"] == "listener"
    assert row["created_by_user_id"] == ACTOR_ID
    assert row["expires_at"] == NOW + timedelta(days=7)
    assert row["link_base_url"] == GOOD_BASE
    assert harness.journal_classes == [KindClass.EXPANSIVE]


async def test_admin_asking_for_the_admin_role_is_403_and_inserts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)

    response = await harness.post(role="admin")

    assert response.status_code == 403
    assert response.json()["code"] == "invitations.role_not_offerable"
    assert harness.engine.inserts() == []
    assert harness.recorded == []


async def test_owner_can_offer_the_admin_role(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.OWNER)

    response = await harness.post(role="admin", expires_in_days=30)

    assert response.status_code == 201
    assert response.json()["role"] == "admin"
    [row] = harness.engine.inserts()
    assert row["offered_role"] == "admin"
    assert row["expires_at"] == NOW + timedelta(days=30)


async def test_an_issuer_disabled_under_the_lock_cannot_invite(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.engine.issuer_status = "disabled"

    response = await harness.post()

    assert response.status_code == 403
    assert harness.engine.inserts() == []


async def test_a_listener_without_invitations_manage_cannot_invite_even_if_it_passed_the_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Carrera H2: la ruta lo dejó pasar y A4 ya lo degradó; bajo el lock sólo es un listener activo.
    harness = _Harness(monkeypatch, Role.LISTENER, permissions=ROLE_PACKAGES[Role.ADMIN])

    response = await harness.post()

    assert response.status_code == 403
    assert response.json()["code"] == "invitations.role_not_offerable"
    assert harness.engine.inserts() == []
    assert harness.recorded == []


async def test_an_admin_whose_permission_was_withdrawn_under_the_lock_cannot_invite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    withdrawn = ROLE_PACKAGES[Role.ADMIN] - {Permission.INVITATIONS_MANAGE}
    harness = _Harness(monkeypatch, Role.ADMIN, service_permissions=withdrawn)

    response = await harness.post()

    assert response.status_code == 403
    assert response.json()["code"] == "invitations.role_not_offerable"
    assert harness.engine.inserts() == []
    assert harness.recorded == []


async def test_database_down_on_list_logs_the_list_operation(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.engine.down = True
    transport = httpx.ASGITransport(app=harness.app)

    with caplog.at_level("ERROR"):
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            response = await client.get("/api/v1/admin/invitations")

    assert response.status_code == 503
    messages = [record.getMessage() for record in caplog.records]
    assert any(message.startswith("admin.invitations.list:") for message in messages)
    assert not any("admin.invitations.create" in message for message in messages)


async def test_an_invalid_client_base_without_public_url_is_400(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)

    response = await harness.post(client_base_url="http://example.com/algo?x=1")

    assert response.status_code == 400
    assert response.json()["code"] == "invitations.base_url_invalid"
    assert harness.engine.inserts() == []


async def test_public_url_wins_even_over_a_garbage_client_base(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, public_url="https://pub.example.net/melora")

    response = await harness.post(client_base_url="basura://???")

    assert response.status_code == 201
    body = response.json()
    assert body["link_uses_public_url"] is True
    assert body["link"] == f"https://pub.example.net/melora/invite/{body['code']}"
    assert harness.engine.inserts()[0]["link_base_url"] == "https://pub.example.net/melora"


async def test_journal_down_is_503_and_inserts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.journal_down = True

    response = await harness.post()

    assert response.status_code == 503
    assert response.json()["code"] == "journal.unavailable"
    assert harness.engine.calls == []
    assert harness.recorded == []


async def test_database_down_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.engine.down = True

    response = await harness.post()

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"


async def test_without_the_permission_it_is_403(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.LISTENER)

    response = await harness.post()

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert harness.engine.calls == []


@pytest.mark.parametrize(
    "bad",
    [{"role": "owner"}, {"expires_in_days": 2}, {"extra": 1}],
)
async def test_invalid_bodies_are_rejected(monkeypatch: pytest.MonkeyPatch, bad: dict) -> None:
    harness = _Harness(monkeypatch, Role.OWNER)

    response = await harness.post(**bad)

    assert response.status_code == 422
    assert harness.engine.inserts() == []


async def test_the_audit_entry_names_the_invite_and_never_the_code(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)

    with caplog.at_level("DEBUG"):
        response = await harness.post()

    body = response.json()
    [entry] = harness.recorded
    assert entry.action is AuditAction.INVITATIONS_CREATE  # type: ignore[attr-defined]
    assert entry.actor.user_id == ACTOR_ID  # type: ignore[attr-defined]
    assert entry.change_summary.as_json() == {"role": "listener"}  # type: ignore[attr-defined]
    assert entry.resource.type is AuditResourceType.INVITE  # type: ignore[attr-defined]
    assert str(entry.resource.id) == body["id"]  # type: ignore[attr-defined]
    assert entry.target_user is None  # type: ignore[attr-defined]

    normalized = normalize_code(body["code"])
    assert normalized is not None
    hexed = code_hash(normalized).hex()
    audited = repr(entry)
    logged = caplog.text
    for secret in (body["code"], normalized, hexed, body["link"]):
        assert secret not in audited
        assert secret not in logged
    assert repr(code_hash(normalized)) not in audited
