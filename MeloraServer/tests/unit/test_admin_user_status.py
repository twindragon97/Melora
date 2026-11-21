"""M24a-2 S3: `POST /admin/users/{id}/disable|enable` sin base (motor doble que registra sentencias).

La integración (sesiones reales, auditoría, línea del diario) es una pieza aparte.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.audit.entry import AuditAction, AuditActor
from melora.identity import credential_reset_access_revocation as reset_revocation
from melora.identity import invitation_issuer_revocation as revocation
from melora.identity import account_state_write
from melora.identity import user_status_change as module
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.admin_user_status import build_admin_user_status_router
from melora.platform.security_journal.writer import JournalUnavailable, KindClass

NOW = datetime(2026, 11, 7, 9, 0, 0, tzinfo=timezone.utc)
OWNER_ID = uuid.UUID(int=1)
ADMIN_ID = uuid.UUID(int=2)
PEER_ADMIN_ID = uuid.UUID(int=5)
LISTENER_ID = uuid.UUID(int=3)
DISABLED_ID = uuid.UUID(int=4)
SESSION_ID = uuid.UUID(int=99)
REVOKED_SESSION_IDS = [uuid.UUID(int=200 + n) for n in range(3)]


def _row(user_id: uuid.UUID, role: Role, status: str = "active") -> dict:
    return {"id": user_id, "role": role.value, "status": status, "display_name": f"User{user_id.int}"}


ROWS = {
    OWNER_ID: _row(OWNER_ID, Role.OWNER),
    ADMIN_ID: _row(ADMIN_ID, Role.ADMIN),
    PEER_ADMIN_ID: _row(PEER_ADMIN_ID, Role.ADMIN),
    LISTENER_ID: _row(LISTENER_ID, Role.LISTENER),
    DISABLED_ID: _row(DISABLED_ID, Role.LISTENER, "disabled"),
}


class _Result:
    def __init__(self, row: dict | None = None, rowcount: int = 1, rows: list[dict] | None = None) -> None:
        self._row = row
        self._rows = rows or []
        self.rowcount = rowcount

    def mappings(self) -> "_Result":
        return self

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._rows)

    def first(self) -> dict | None:
        return self._row

    def all(self) -> list[dict]:
        return self._rows


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        yield self

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        if self._engine.down:
            raise OperationalError("SELECT", {}, OSError("caida"))
        self._engine.calls.append((statement, params))
        self._engine.order.append(statement)
        if statement is module._LOCK_USER_SQL:
            return _Result(ROWS.get(params["user_id"]))
        if statement is module._REVOKE_SESSIONS_SQL:
            return _Result(rows=[{"id": REVOKED_SESSION_IDS[n]} for n in range(3)])
        if statement is revocation._SELECT_PENDING_SQL:
            return _Result(rows=list(self._engine.pending))
        if statement is revocation._REVOKE_SQL:
            return _Result(rows=[row for row in self._engine.pending if row["id"] in params["ids"]])
        if statement is reset_revocation._REVOKE_ON_OR_ISSUED_BY_SQL:
            return _Result(rows=list(self._engine.resets))
        return _Result()


class _Engine:
    def __init__(self) -> None:
        self.calls: list[tuple[object, dict | None]] = []
        self.order: list[object] = []
        self.down = False
        self.pending: list[dict] = []  # invitaciones pendientes del objetivo
        self.resets: list[dict] = []  # resets que devolvería el UPDATE de A3

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)

    def ran(self, statement: object) -> list[dict | None]:
        return [params for sql, params in self.calls if sql is statement]


class _Store:
    def __init__(self, role: Role) -> None:
        self._role = role
        self.connections: list[object] = []

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        self.connections.append(connection)
        return EffectivePermissions(permissions=ROLE_PACKAGES[self._role], version=1)


class _Journal:
    def __init__(self) -> None:
        self.down = False
        self.flushes = 0
        self.classes: list[KindClass] = []

    def preflight(self, klass: KindClass) -> Exception | None:
        self.classes.append(klass)
        if not self.down:
            return None
        failure = JournalUnavailable("diario no escribible")
        if klass is KindClass.RESTRICTIVE:
            return failure
        raise failure

    async def flush(self) -> None:
        self.flushes += 1


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, role: Role, actor_id: uuid.UUID) -> None:
        self.engine = _Engine()
        self.journal = _Journal()
        self.staged: list[tuple[str, dict, uuid.UUID | None]] = []
        self.recorded: list[object] = []
        self.actor_id = actor_id
        self.role = role

        async def fake_stage(connection, kind, payload, user_id=None, **_):  # type: ignore[no-untyped-def]
            self.engine.order.append("stage")
            self.staged.append((kind, dict(payload), user_id))

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.engine.order.append("record")
            self.recorded.append(entry)

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            return AuditActor.user(
                user_id=user_id, display_name="Actor", role=role, session_id=session_id
            )

        async def fake_notify_disabled(connection, user_id):  # type: ignore[no-untyped-def]
            self.engine.order.append("notify:status_changed")

        async def fake_notify_permissions(connection, user_id):  # type: ignore[no-untyped-def]
            self.engine.order.append("notify:permissions_changed")

        async def fake_notify_sessions(connection, user_id, session_ids, reason_code):  # type: ignore[no-untyped-def]
            self.engine.order.append("notify:session_revoked")
            self.revoked_notified = (user_id, list(session_ids), reason_code)

        self.revoked_notified: tuple | None = None
        monkeypatch.setattr(module, "notify_account_disabled", fake_notify_disabled)
        monkeypatch.setattr(module, "notify_permissions_changed", fake_notify_permissions)
        monkeypatch.setattr(module, "notify_sessions_revoked", fake_notify_sessions)
        monkeypatch.setattr(module, "stage", fake_stage)
        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(revocation, "record", fake_record)
        monkeypatch.setattr(reset_revocation, "record", fake_record)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)
        store = _Store(role)
        self.service = module.UserStatusService(
            engine=self.engine,  # type: ignore[arg-type]
            permission_store=store,  # type: ignore[arg-type]
            journal_preflight=self.journal.preflight,
            journal_flush=self.journal.flush,
            clock=lambda: NOW,
        )
        app = FastAPI()
        app.include_router(build_admin_user_status_router(self.service))
        app.state.permission_store = store
        session = AuthenticatedSession(
            user_id=actor_id,
            session_id=SESSION_ID,
            role=role.value,
            remember_device=False,
            access_token_expires_at=NOW + timedelta(hours=1),
        )
        app.dependency_overrides[require_session] = lambda: session
        install_error_handlers(app)
        self.app = app

    async def post(self, target: object, action: str) -> httpx.Response:
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            return await client.post(f"/api/v1/admin/users/{target}/{action}")

    def writes(self) -> list[object]:
        return [s for s in self.engine.order if s is not module._LOCK_USER_SQL]


@pytest.fixture
def owner(monkeypatch: pytest.MonkeyPatch) -> _Harness:
    return _Harness(monkeypatch, Role.OWNER, OWNER_ID)


async def test_a_disabled_actor_under_the_lock_is_403_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # La sesión era válida al entrar; otro Owner desactivó al Admin y confirmó antes de que éste obtuviera el bloqueo.
    monkeypatch.setitem(ROWS, ADMIN_ID, _row(ADMIN_ID, Role.ADMIN, "disabled"))
    harness = _Harness(monkeypatch, Role.ADMIN, ADMIN_ID)

    for action in ("disable", "enable"):
        response = await harness.post(LISTENER_ID, action)
        assert response.status_code == 403
        assert response.json()["code"] == "auth.permission_denied"
    assert harness.writes() == []
    assert harness.staged == [] and harness.recorded == []
    assert harness.journal.flushes == 0


def _pending(role: str) -> dict:
    return {"id": uuid.uuid4(), "offered_role": role}


async def test_disabling_an_admin_revokes_all_pending_invitations_with_the_actor_in_the_audit(
    owner: _Harness,
) -> None:
    owner.engine.pending = [_pending("listener"), _pending("admin")]

    assert (await owner.post(PEER_ADMIN_ID, "disable")).status_code == 204

    assert owner.engine.ran(revocation._SELECT_PENDING_SQL) == [{"issuer_id": PEER_ADMIN_ID, "now": NOW}]
    (revoke_params,) = owner.engine.ran(revocation._REVOKE_SQL)
    assert revoke_params["ids"] == [row["id"] for row in owner.engine.pending]
    revoke_entries = [e for e in owner.recorded if e.action is AuditAction.INVITATIONS_REVOKE]  # type: ignore[attr-defined]
    assert len(revoke_entries) == 2
    for entry, pending in zip(revoke_entries, owner.engine.pending):
        assert entry.actor.user_id == OWNER_ID  # type: ignore[attr-defined]
        assert entry.resource.id == pending["id"]  # type: ignore[attr-defined]
        assert entry.change_summary.as_json() == {  # type: ignore[attr-defined]
            "role": pending["offered_role"],
            "cause": "issuer_lost_authority",
        }
    # Pendientes = no revocadas, no agotadas, no caducadas: lo decide la consulta, no el código.
    for clause in ("revoked_at IS NULL", "uses < max_uses", "expires_at > :now"):
        assert clause in str(revocation._SELECT_PENDING_SQL)
    assert "FOR UPDATE" in str(revocation._SELECT_PENDING_SQL)


async def test_disabling_revokes_resets_on_and_issued_by_the_user_with_the_actor_in_the_audit(
    owner: _Harness,
) -> None:
    owner.engine.resets = [{"user_id": LISTENER_ID, "display_name": "Luis", "role": "listener"}]

    assert (await owner.post(PEER_ADMIN_ID, "disable")).status_code == 204

    assert owner.engine.ran(reset_revocation._REVOKE_ON_OR_ISSUED_BY_SQL) == [
        {"user_id": PEER_ADMIN_ID}
    ]
    (entry,) = [e for e in owner.recorded if e.action is AuditAction.USERS_CREDENTIAL_RESET_REVOKED]  # type: ignore[attr-defined]
    assert entry.actor.user_id == OWNER_ID  # type: ignore[attr-defined]
    assert entry.target_user.user_id == LISTENER_ID  # type: ignore[attr-defined]
    assert entry.change_summary.as_json() == {"cause": "access_changed"}  # type: ignore[attr-defined]


async def test_enabling_does_not_revoke_resets(owner: _Harness) -> None:
    owner.engine.resets = [{"user_id": DISABLED_ID, "display_name": "x", "role": "listener"}]

    assert (await owner.post(DISABLED_ID, "enable")).status_code == 204

    assert owner.engine.ran(reset_revocation._REVOKE_ON_OR_ISSUED_BY_SQL) == []
    assert [e for e in owner.recorded if e.action is AuditAction.USERS_CREDENTIAL_RESET_REVOKED] == []  # type: ignore[attr-defined]


async def test_enabling_does_not_touch_invitations(owner: _Harness) -> None:
    owner.engine.pending = [_pending("listener")]

    assert (await owner.post(DISABLED_ID, "enable")).status_code == 204

    assert owner.engine.ran(revocation._SELECT_PENDING_SQL) == []
    assert owner.engine.ran(revocation._REVOKE_SQL) == []


async def test_permissions_are_read_on_the_locking_connection(owner: _Harness) -> None:
    seen: list[object] = []
    original = owner.engine.connect

    @asynccontextmanager
    async def spying_connect():  # type: ignore[no-untyped-def]
        async with original() as connection:
            seen.append(connection)
            yield connection

    owner.engine.connect = spying_connect  # type: ignore[method-assign]

    assert (await owner.post(LISTENER_ID, "disable")).status_code == 204

    assert len(seen) == 1  # ninguna conexión más del pool dentro de la transacción
    # La ruta también lee los permisos (sin conexión propia); la lectura del servicio es la última.
    assert owner.service._permission_store.connections[-1] is seen[0]  # type: ignore[attr-defined]


async def test_owner_disables_listener_revokes_all_sessions_audits_and_stages_last(owner: _Harness) -> None:
    response = await owner.post(LISTENER_ID, "disable")

    assert response.status_code == 204
    update = owner.engine.ran(account_state_write.UPDATE_STATUS_SQL)
    assert update == [{"status": "disabled", "now": NOW, "user_id": LISTENER_ID}]
    revocation = {"now": NOW, "reason": "account_disabled", "user_id": LISTENER_ID}
    assert owner.engine.ran(module._REVOKE_SESSIONS_SQL) == [revocation]
    assert owner.engine.ran(module._REVOKE_REFRESH_TOKENS_SQL) == [revocation]
    (entry,) = owner.recorded
    assert entry.action is AuditAction.USERS_DISABLE  # type: ignore[attr-defined]
    assert entry.target_user.user_id == LISTENER_ID  # type: ignore[attr-defined]
    assert entry.change_summary.as_json() == {"scope": "all", "revoked_count": 3}  # type: ignore[attr-defined]
    assert owner.staged == [("user_disabled", {"via": "admin"}, LISTENER_ID)]
    assert owner.engine.order[-4:] == [
        "record",
        "notify:status_changed",
        "notify:session_revoked",
        "stage",
    ]
    assert owner.revoked_notified == (LISTENER_ID, REVOKED_SESSION_IDS, "account_disabled")
    assert owner.journal.flushes == 1
    assert owner.journal.classes == [KindClass.RESTRICTIVE]


async def test_the_update_bumps_permissions_version(owner: _Harness) -> None:
    assert "permissions_version = permissions_version + 1" in str(account_state_write.UPDATE_STATUS_SQL)


async def test_actor_and_target_rows_are_locked_in_id_order(owner: _Harness) -> None:
    await owner.post(LISTENER_ID, "disable")

    locks = [p["user_id"] for p in owner.engine.ran(module._LOCK_USER_SQL)]  # type: ignore[index]
    assert locks == [OWNER_ID, LISTENER_ID]
    assert locks == sorted(locks)


async def test_owner_enables_disabled_user(owner: _Harness) -> None:
    response = await owner.post(DISABLED_ID, "enable")

    assert response.status_code == 204
    assert owner.engine.ran(account_state_write.UPDATE_STATUS_SQL) == [
        {"status": "active", "now": NOW, "user_id": DISABLED_ID}
    ]
    assert owner.engine.ran(module._REVOKE_SESSIONS_SQL) == []
    assert owner.recorded[0].action is AuditAction.USERS_ENABLE  # type: ignore[attr-defined]
    assert owner.staged == [("user_enabled", {"via": "admin"}, DISABLED_ID)]
    assert owner.engine.order[-3:] == ["record", "notify:permissions_changed", "stage"]
    assert owner.journal.classes == [KindClass.EXPANSIVE]
    assert owner.journal.flushes == 1


@pytest.mark.parametrize(
    ("role", "actor_id", "target", "action", "status", "code"),
    [
        (Role.OWNER, OWNER_ID, OWNER_ID, "disable", 403, "users.target_is_self"),
        (Role.ADMIN, ADMIN_ID, ADMIN_ID, "disable", 403, "users.target_is_self"),
        (Role.ADMIN, ADMIN_ID, OWNER_ID, "disable", 403, "users.target_is_owner"),
        (Role.ADMIN, ADMIN_ID, PEER_ADMIN_ID, "disable", 403, "users.target_is_peer_admin"),
        (Role.OWNER, OWNER_ID, DISABLED_ID, "disable", 409, "users.target_disabled"),
        (Role.OWNER, OWNER_ID, LISTENER_ID, "enable", 409, "users.target_not_disabled"),
    ],
)
async def test_denials_carry_the_stable_code_and_change_nothing(
    monkeypatch: pytest.MonkeyPatch,
    role: Role,
    actor_id: uuid.UUID,
    target: uuid.UUID,
    action: str,
    status: int,
    code: str,
) -> None:
    harness = _Harness(monkeypatch, role, actor_id)

    response = await harness.post(target, action)

    assert response.status_code == status
    assert response.json()["code"] == code
    assert harness.writes() == []
    assert harness.staged == [] and harness.recorded == []
    assert harness.journal.flushes == 0


async def test_admin_can_disable_a_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, ADMIN_ID)

    assert (await harness.post(LISTENER_ID, "disable")).status_code == 204


async def test_listener_without_users_manage_is_403_before_any_query(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.LISTENER, LISTENER_ID)

    response = await harness.post(DISABLED_ID, "enable")

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert harness.engine.calls == []


@pytest.mark.parametrize("target", [uuid.UUID(int=777), "not-a-uuid"])
async def test_unknown_or_malformed_id_is_404(owner: _Harness, target: object) -> None:
    response = await owner.post(target, "disable")

    assert response.status_code == 404
    assert response.json()["code"] == "users.not_found"
    assert owner.writes() == []


async def test_actor_without_users_read_gets_the_same_404(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.OWNER, OWNER_ID)

    class _NoRead(_Store):
        async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
            from melora.identity.permissions import Permission

            return EffectivePermissions(
                permissions=ROLE_PACKAGES[Role.OWNER] - {Permission.USERS_READ}, version=1
            )

    harness.service._permission_store = _NoRead(Role.OWNER)  # type: ignore[assignment]

    response = await harness.post(LISTENER_ID, "disable")

    assert response.status_code == 404
    assert harness.writes() == []


async def test_disable_proceeds_with_the_journal_down_and_leaves_the_line_staged(owner: _Harness) -> None:
    owner.journal.down = True

    response = await owner.post(LISTENER_ID, "disable")

    assert response.status_code == 204
    assert owner.staged == [("user_disabled", {"via": "admin"}, LISTENER_ID)]
    assert owner.engine.ran(module._REVOKE_SESSIONS_SQL) != []


async def test_enable_with_the_journal_down_is_503_without_touching_the_database(owner: _Harness) -> None:
    owner.journal.down = True

    response = await owner.post(DISABLED_ID, "enable")

    assert response.status_code == 503
    assert response.json()["code"] == "journal.unavailable"
    assert owner.engine.calls == []
    assert owner.staged == [] and owner.recorded == []
    assert owner.journal.flushes == 0


async def test_database_down_is_503_unavailable(owner: _Harness) -> None:
    owner.engine.down = True

    response = await owner.post(LISTENER_ID, "disable")

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert owner.journal.flushes == 0


async def test_a_failing_flush_does_not_undo_the_change(owner: _Harness) -> None:
    async def failing_flush() -> None:
        raise OSError("disco lleno")

    owner.service._journal_flush = failing_flush  # type: ignore[assignment]

    assert (await owner.post(LISTENER_ID, "disable")).status_code == 204
