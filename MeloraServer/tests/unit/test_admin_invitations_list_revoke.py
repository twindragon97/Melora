"""M24a-3 S3b: `GET` y `DELETE /admin/invitations` sin base (motor doble con una tabla en memoria).

El doble aplica el filtro de cada sentencia según *qué sentencia* recibe (la de Owner o la de Admin) y sus
parámetros; que el SQL real filtre bien es de la prueba de integración, una pieza aparte.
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
from melora.identity import invitation_manage as module
from melora.identity.invitation_create import InvitationCreateService
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.admin_invitations import build_admin_invitations_router

NOW = datetime(2026, 11, 7, 9, 0, 0, tzinfo=timezone.utc)
ACTOR_ID = uuid.UUID(int=1)
OTHER_ID = uuid.UUID(int=2)
SESSION_ID = uuid.UUID(int=99)


def _row(number: int, *, creator: uuid.UUID, name: str, role: str = "listener", age_minutes: int = 0) -> dict:
    return {
        "id": uuid.UUID(int=1000 + number),
        "offered_role": role,
        "created_by_user_id": creator,
        "display_name": name,
        "created_at": NOW - timedelta(minutes=age_minutes),
        "expires_at": NOW + timedelta(days=7),
        "link_base_url": "https://music.example.org",
        "revoked_at": None,
        "uses": 0,
        "max_uses": 1,
    }


def _pending(row: dict, now: datetime) -> bool:
    return row["revoked_at"] is None and row["uses"] < row["max_uses"] and row["expires_at"] > now


class _Result:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[dict]:
        return list(self._rows)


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
        if statement is module._SELECT_ACTOR_ROLE_SQL:
            return _Result([{"role": engine.actor_role.value, "status": engine.actor_status}])
        if statement in (module._LIST_SQL, module._LIST_OWN_SQL):
            rows = [r for r in engine.table if _pending(r, params["now"])]
            if statement is module._LIST_OWN_SQL:
                rows = [r for r in rows if r["created_by_user_id"] == params["actor_id"]]
            return _Result(sorted(rows, key=lambda r: r["created_at"], reverse=True))
        if statement in (module._REVOKE_SQL, module._REVOKE_OWN_SQL):
            rows = [
                r
                for r in engine.table
                if r["id"] == params["invitation_id"] and _pending(r, params["now"])
            ]
            if statement is module._REVOKE_OWN_SQL:
                rows = [r for r in rows if r["created_by_user_id"] == params["actor_id"]]
            for r in rows:
                r["revoked_at"] = params["now"]
            return _Result([{"offered_role": r["offered_role"]} for r in rows])
        raise AssertionError(f"sentencia inesperada: {statement}")


class _Engine:
    def __init__(self, actor_role: Role, table: list[dict]) -> None:
        self.actor_role = actor_role
        self.table = table
        self.calls: list[tuple[object, dict | None]] = []
        self.down = False
        self.actor_status = "active"

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)


class _Store:
    def __init__(self, role: Role) -> None:
        self._role = role

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        return EffectivePermissions(permissions=ROLE_PACKAGES[self._role], version=1)


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, role: Role, table: list[dict]) -> None:
        self.engine = _Engine(role, table)
        self.recorded: list[object] = []

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.recorded.append(entry)

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            return AuditActor.user(user_id=user_id, display_name="Actor", role=role, session_id=session_id)

        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)

        create = InvitationCreateService(
            engine=self.engine,  # type: ignore[arg-type]
            permission_store=None,  # type: ignore[arg-type]
            journal_preflight=lambda klass: None,
            public_url=lambda: None,
            clock=lambda: NOW,
        )
        manage = module.InvitationManageService(engine=self.engine, clock=lambda: NOW)  # type: ignore[arg-type]
        app = FastAPI()
        app.include_router(build_admin_invitations_router(create, manage))
        app.state.permission_store = _Store(role)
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

    async def request(self, method: str, path: str = "") -> httpx.Response:
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            return await client.request(method, "/api/v1/admin/invitations" + path)


def _mixed_table() -> list[dict]:
    expired = _row(4, creator=ACTOR_ID, name="Yo")
    expired["expires_at"] = NOW - timedelta(seconds=1)
    revoked = _row(5, creator=ACTOR_ID, name="Yo")
    revoked["revoked_at"] = NOW - timedelta(hours=1)
    used = _row(6, creator=ACTOR_ID, name="Yo")
    used["uses"] = 1
    return [
        _row(1, creator=ACTOR_ID, name="Yo", age_minutes=30),
        _row(2, creator=OTHER_ID, name="Otra", role="admin", age_minutes=10),
        _row(3, creator=ACTOR_ID, name="Yo", age_minutes=5),
        expired,
        revoked,
        used,
    ]


async def test_admin_lists_only_own_pending_newest_first_with_the_exact_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _mixed_table())

    response = await harness.request("GET")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"invitations"}
    assert [item["id"] for item in body["invitations"]] == [str(uuid.UUID(int=1003)), str(uuid.UUID(int=1001))]
    assert body["invitations"][0] == {
        "id": str(uuid.UUID(int=1003)),
        "role": "listener",
        "created_by": {"user_id": str(ACTOR_ID), "display_name": "Yo"},
        "created_at": (NOW - timedelta(minutes=5)).isoformat(),
        "expires_at": (NOW + timedelta(days=7)).isoformat(),
        "link_base_url": "https://music.example.org",
    }
    assert "code" not in response.text and "hash" not in response.text


async def test_owner_lists_everyone_pending_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.OWNER, _mixed_table())

    response = await harness.request("GET")

    assert response.status_code == 200
    items = response.json()["invitations"]
    assert [item["id"] for item in items] == [
        str(uuid.UUID(int=1003)),
        str(uuid.UUID(int=1002)),
        str(uuid.UUID(int=1001)),
    ]
    assert items[1]["role"] == "admin"
    assert items[1]["created_by"] == {"user_id": str(OTHER_ID), "display_name": "Otra"}
    assert harness.recorded == []


def test_both_statements_carry_the_three_pending_conditions() -> None:
    for statement in (module._LIST_SQL, module._LIST_OWN_SQL, module._REVOKE_SQL, module._REVOKE_OWN_SQL):
        sql = str(statement)
        assert "revoked_at IS NULL" in sql
        assert "uses < i.max_uses" in sql
        assert "expires_at > :now" in sql
    assert "created_by_user_id = :actor_id" in str(module._LIST_OWN_SQL)
    assert "created_by_user_id = :actor_id" in str(module._REVOKE_OWN_SQL)
    assert "code_hash" not in str(module._LIST_SQL)


async def test_admin_revokes_own_invitation_with_an_audit_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    table = _mixed_table()
    harness = _Harness(monkeypatch, Role.ADMIN, table)

    response = await harness.request("DELETE", f"/{uuid.UUID(int=1001)}")

    assert response.status_code == 204
    assert response.content == b""
    assert table[0]["revoked_at"] == NOW
    [entry] = harness.recorded
    assert entry.action is AuditAction.INVITATIONS_REVOKE  # type: ignore[attr-defined]
    assert entry.actor.user_id == ACTOR_ID  # type: ignore[attr-defined]
    assert entry.resource.type is AuditResourceType.INVITE  # type: ignore[attr-defined]
    assert entry.resource.id == uuid.UUID(int=1001)  # type: ignore[attr-defined]
    assert entry.change_summary.as_json() == {"role": "listener", "cause": "manual"}  # type: ignore[attr-defined]


async def test_admin_revoking_someone_elses_invitation_is_404_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _mixed_table()
    harness = _Harness(monkeypatch, Role.ADMIN, table)

    response = await harness.request("DELETE", f"/{uuid.UUID(int=1002)}")

    assert response.status_code == 404
    assert response.json()["code"] == "invitations.not_found"
    assert table[1]["revoked_at"] is None
    assert harness.recorded == []


async def test_owner_revokes_someone_elses_invitation(monkeypatch: pytest.MonkeyPatch) -> None:
    table = _mixed_table()
    harness = _Harness(monkeypatch, Role.OWNER, table)

    response = await harness.request("DELETE", f"/{uuid.UUID(int=1002)}")

    assert response.status_code == 204
    assert table[1]["revoked_at"] == NOW
    [entry] = harness.recorded
    assert entry.change_summary.as_json() == {"role": "admin", "cause": "manual"}  # type: ignore[attr-defined]


@pytest.mark.parametrize("target", [uuid.UUID(int=9999), uuid.UUID(int=1005), uuid.UUID(int=1004), uuid.UUID(int=1006)])
async def test_unknown_revoked_expired_or_used_is_the_same_404(
    monkeypatch: pytest.MonkeyPatch, target: uuid.UUID
) -> None:
    harness = _Harness(monkeypatch, Role.OWNER, _mixed_table())

    response = await harness.request("DELETE", f"/{target}")

    assert response.status_code == 404
    assert response.json()["code"] == "invitations.not_found"
    assert harness.recorded == []


async def test_a_non_active_actor_has_no_role_so_lists_nothing_and_revokes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _mixed_table()
    harness = _Harness(monkeypatch, Role.OWNER, table)
    harness.engine.actor_status = "disabled"

    listed = await harness.request("GET")
    revoked = await harness.request("DELETE", f"/{uuid.UUID(int=1002)}")

    assert listed.status_code == 200
    assert listed.json() == {"invitations": []}
    assert revoked.status_code == 404
    assert table[1]["revoked_at"] is None
    assert harness.recorded == []


async def test_a_malformed_id_is_the_same_404(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.OWNER, _mixed_table())

    response = await harness.request("DELETE", "/no-es-un-uuid")

    assert response.status_code == 404
    assert response.json()["code"] == "invitations.not_found"


async def test_revoking_twice_is_204_then_404(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _mixed_table())

    first = await harness.request("DELETE", f"/{uuid.UUID(int=1001)}")
    second = await harness.request("DELETE", f"/{uuid.UUID(int=1001)}")

    assert (first.status_code, second.status_code) == (204, 404)
    assert len(harness.recorded) == 1


@pytest.mark.parametrize(("method", "path"), [("GET", ""), ("DELETE", f"/{uuid.UUID(int=1001)}")])
async def test_without_the_permission_it_is_403(
    monkeypatch: pytest.MonkeyPatch, method: str, path: str
) -> None:
    harness = _Harness(monkeypatch, Role.LISTENER, _mixed_table())

    response = await harness.request(method, path)

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert harness.engine.calls == []


@pytest.mark.parametrize(("method", "path"), [("GET", ""), ("DELETE", f"/{uuid.UUID(int=1001)}")])
async def test_database_down_is_503(monkeypatch: pytest.MonkeyPatch, method: str, path: str) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, _mixed_table())
    harness.engine.down = True

    response = await harness.request(method, path)

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
