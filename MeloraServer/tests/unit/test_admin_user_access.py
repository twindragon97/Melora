"""M24a-2 S4: `PUT /admin/users/{id}/role|permissions` sin base (motor doble que registra sentencias).

La integración (filas reales, auditoría, línea del diario) es una pieza aparte.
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
from melora.identity import account_state_write
from melora.identity import credential_reset_access_revocation as reset_revocation
from melora.identity import invitation_issuer_revocation as revocation
from melora.identity import user_access_change as module
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role, check_permission_changes
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.admin_user_access import build_admin_user_access_router
from melora.platform.security_journal.writer import JournalUnavailable, KindClass

NOW = datetime(2026, 11, 7, 9, 0, 0, tzinfo=timezone.utc)
OWNER_ID = uuid.UUID(int=1)
ADMIN_ID = uuid.UUID(int=2)
PEER_ADMIN_ID = uuid.UUID(int=5)
LISTENER_ID = uuid.UUID(int=3)
DISABLED_ID = uuid.UUID(int=4)
SESSION_ID = uuid.UUID(int=99)
DOWNLOADS = Permission.DOWNLOADS_REQUEST.value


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
    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = rows or []

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[dict]:
        return self._rows

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._rows)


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
            row = ROWS.get(params["user_id"])
            return _Result([row] if row else [])
        if statement is module._SELECT_REVOKED_SQL:
            return _Result([{"permission": p} for p in sorted(self._engine.revoked)])
        if statement is revocation._SELECT_PENDING_SQL:
            return _Result(list(self._engine.pending))
        if statement is revocation._REVOKE_SQL:
            return _Result([row for row in self._engine.pending if row["id"] in params["ids"]])
        if statement in (
            reset_revocation._REVOKE_ON_OR_ISSUED_BY_SQL,
            reset_revocation._REVOKE_ISSUED_BY_SQL,
        ):
            return _Result(list(self._engine.resets))
        return _Result()


class _Engine:
    def __init__(self) -> None:
        self.calls: list[tuple[object, dict | None]] = []
        self.order: list[object] = []
        self.down = False
        self.revoked: set[str] = set()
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
        self.overrides: dict[uuid.UUID, frozenset[Permission]] = {}

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        self.connections.append(connection)
        if user_id in self.overrides:  # permisos efectivos de un objetivo concreto
            return EffectivePermissions(permissions=self.overrides[user_id], version=1)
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

        async def fake_notify(connection, user_id):  # type: ignore[no-untyped-def]
            self.engine.order.append("notify")

        monkeypatch.setattr(module, "notify_permissions_changed", fake_notify)
        monkeypatch.setattr(module, "stage", fake_stage)
        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(revocation, "record", fake_record)
        monkeypatch.setattr(reset_revocation, "record", fake_record)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)
        store = _Store(role)
        self.store = store
        self.service = module.UserAccessService(
            engine=self.engine,  # type: ignore[arg-type]
            permission_store=store,  # type: ignore[arg-type]
            journal_preflight=self.journal.preflight,
            journal_flush=self.journal.flush,
            clock=lambda: NOW,
        )
        app = FastAPI()
        app.include_router(build_admin_user_access_router(self.service))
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

    async def put(self, target: object, what: str, body: dict) -> httpx.Response:
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            return await client.put(f"/api/v1/admin/users/{target}/{what}", json=body)

    def writes(self) -> list[object]:
        return [s for s in self.engine.order if s is not module._LOCK_USER_SQL]


@pytest.fixture
def owner(monkeypatch: pytest.MonkeyPatch) -> _Harness:
    return _Harness(monkeypatch, Role.OWNER, OWNER_ID)


# --- rol ---------------------------------------------------------------------


async def test_owner_promotes_a_listener_bumps_version_audits_and_stages_last(owner: _Harness) -> None:
    response = await owner.put(LISTENER_ID, "role", {"role": "admin"})

    assert response.status_code == 204
    assert owner.engine.ran(account_state_write.UPDATE_ROLE_SQL) == [
        {"role": "admin", "now": NOW, "user_id": LISTENER_ID}
    ]
    assert "permissions_version = permissions_version + 1" in str(account_state_write.UPDATE_ROLE_SQL)
    (entry,) = owner.recorded
    assert entry.action is AuditAction.USERS_ROLE_CHANGE  # type: ignore[attr-defined]
    assert entry.target_user.user_id == LISTENER_ID  # type: ignore[attr-defined]
    assert entry.change_summary.as_json() == {  # type: ignore[attr-defined]
        "role_before": "listener",
        "role_after": "admin",
    }
    assert owner.staged == [("role_changed", {"from": "listener", "to": "admin"}, LISTENER_ID)]
    assert owner.engine.order[-3:] == ["record", "notify", "stage"]
    assert owner.journal.classes == [KindClass.EXPANSIVE]
    assert owner.journal.flushes == 1


_ALLOWED = check_permission_changes(frozenset({Permission.DOWNLOADS_REQUEST}), {Permission.DOWNLOADS_REQUEST})


def _pending(role: str) -> dict:
    return {"id": uuid.uuid4(), "offered_role": role}


def _revoke_entries(harness: _Harness) -> list[object]:
    return [e for e in harness.recorded if e.action is AuditAction.INVITATIONS_REVOKE]  # type: ignore[attr-defined]


async def test_demoting_an_admin_revokes_all_their_pending_invitations(owner: _Harness) -> None:
    owner.engine.pending = [_pending("listener"), _pending("admin")]
    owner.store.overrides[PEER_ADMIN_ID] = ROLE_PACKAGES[Role.LISTENER]

    assert (await owner.put(PEER_ADMIN_ID, "role", {"role": "listener"})).status_code == 204

    assert owner.engine.ran(revocation._SELECT_PENDING_SQL) == [{"issuer_id": PEER_ADMIN_ID, "now": NOW}]
    entries = _revoke_entries(owner)
    assert len(entries) == 2
    for entry, pending in zip(entries, owner.engine.pending):
        assert entry.actor.user_id == OWNER_ID  # type: ignore[attr-defined]
        assert entry.resource.id == pending["id"]  # type: ignore[attr-defined]
        assert entry.change_summary.as_json()["cause"] == "issuer_lost_authority"  # type: ignore[attr-defined]


async def test_promoting_a_listener_revokes_nothing(owner: _Harness) -> None:
    owner.engine.pending = [_pending("listener")]
    owner.store.overrides[LISTENER_ID] = ROLE_PACKAGES[Role.ADMIN]

    assert (await owner.put(LISTENER_ID, "role", {"role": "admin"})).status_code == 204

    assert owner.engine.ran(revocation._REVOKE_SQL) == []
    assert _revoke_entries(owner) == []


async def test_withdrawing_invitations_manage_revokes_pending_invitations(
    owner: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Hoy sólo `downloads.request` es retirable (D-35); la regla de A4 cubre ya el día que se amplíe el conjunto.
    monkeypatch.setattr(module, "check_permission_changes", lambda *_: _ALLOWED)
    owner.engine.pending = [_pending("listener")]
    owner.store.overrides[PEER_ADMIN_ID] = ROLE_PACKAGES[Role.ADMIN] - {Permission.INVITATIONS_MANAGE}

    result = await owner.service.change_permissions(
        actor_id=OWNER_ID,
        session_id=SESSION_ID,
        target_id=PEER_ADMIN_ID,
        revoked=frozenset({Permission.INVITATIONS_MANAGE}),
    )

    assert result.changed is True  # type: ignore[union-attr]
    assert len(_revoke_entries(owner)) == 1


async def test_withdrawing_another_permission_revokes_nothing(owner: _Harness) -> None:
    owner.engine.pending = [_pending("listener")]
    owner.store.overrides[PEER_ADMIN_ID] = ROLE_PACKAGES[Role.ADMIN] - {Permission.DOWNLOADS_REQUEST}

    response = await owner.put(PEER_ADMIN_ID, "permissions", {"revoked": [DOWNLOADS]})

    assert response.status_code == 204
    assert owner.engine.ran(revocation._REVOKE_SQL) == []
    assert _revoke_entries(owner) == []


def _reset_revoke_entries(harness: _Harness) -> list[object]:
    return [e for e in harness.recorded if e.action is AuditAction.USERS_CREDENTIAL_RESET_REVOKED]  # type: ignore[attr-defined]


_ONE_RESET = {"user_id": LISTENER_ID, "display_name": "Luis", "role": "listener"}


@pytest.mark.parametrize(
    ("target", "new_role"), [(LISTENER_ID, "admin"), (PEER_ADMIN_ID, "listener")]
)
async def test_any_role_change_revokes_resets_on_and_issued_by_the_user(
    owner: _Harness, target: uuid.UUID, new_role: str
) -> None:
    owner.engine.resets = [_ONE_RESET]

    assert (await owner.put(target, "role", {"role": new_role})).status_code == 204

    assert owner.engine.ran(reset_revocation._REVOKE_ON_OR_ISSUED_BY_SQL) == [{"user_id": target}]
    (entry,) = _reset_revoke_entries(owner)
    assert entry.actor.user_id == OWNER_ID  # type: ignore[attr-defined]
    assert entry.change_summary.as_json() == {"cause": "access_changed"}  # type: ignore[attr-defined]


async def test_an_unchanged_role_revokes_no_resets(owner: _Harness) -> None:
    owner.engine.resets = [_ONE_RESET]

    assert (await owner.put(LISTENER_ID, "role", {"role": "listener"})).status_code == 204

    assert owner.engine.ran(reset_revocation._REVOKE_ON_OR_ISSUED_BY_SQL) == []


async def test_withdrawing_a_permission_that_is_not_users_manage_keeps_issued_resets(owner: _Harness) -> None:
    owner.engine.resets = [_ONE_RESET]
    owner.store.overrides[PEER_ADMIN_ID] = ROLE_PACKAGES[Role.ADMIN] - {Permission.DOWNLOADS_REQUEST}

    assert (await owner.put(PEER_ADMIN_ID, "permissions", {"revoked": [DOWNLOADS]})).status_code == 204

    assert owner.engine.ran(reset_revocation._REVOKE_ISSUED_BY_SQL) == []
    assert owner.engine.ran(reset_revocation._REVOKE_ON_OR_ISSUED_BY_SQL) == []
    assert _reset_revoke_entries(owner) == []


async def test_losing_users_manage_revokes_the_resets_the_user_issued(
    owner: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Hoy sólo `downloads.request` es retirable (D-35); la regla cubre ya el día que se amplíe el conjunto.
    monkeypatch.setattr(module, "check_permission_changes", lambda *_: _ALLOWED)
    owner.engine.resets = [_ONE_RESET]
    owner.store.overrides[PEER_ADMIN_ID] = ROLE_PACKAGES[Role.ADMIN] - {Permission.USERS_MANAGE}

    result = await owner.service.change_permissions(
        actor_id=OWNER_ID,
        session_id=SESSION_ID,
        target_id=PEER_ADMIN_ID,
        revoked=frozenset({Permission.USERS_MANAGE}),
    )

    assert result.changed is True  # type: ignore[union-attr]
    assert owner.engine.ran(reset_revocation._REVOKE_ISSUED_BY_SQL) == [{"user_id": PEER_ADMIN_ID}]
    (entry,) = _reset_revoke_entries(owner)
    assert entry.actor.user_id == OWNER_ID  # type: ignore[attr-defined]


async def test_owner_demotes_an_admin_as_restrictive(owner: _Harness) -> None:
    response = await owner.put(PEER_ADMIN_ID, "role", {"role": "listener"})

    assert response.status_code == 204
    assert owner.engine.ran(account_state_write.UPDATE_ROLE_SQL) == [
        {"role": "listener", "now": NOW, "user_id": PEER_ADMIN_ID}
    ]
    assert owner.staged == [("role_changed", {"from": "admin", "to": "listener"}, PEER_ADMIN_ID)]
    assert owner.journal.classes == [KindClass.RESTRICTIVE]
    assert owner.engine.ran(account_state_write.DELETE_GRANT_SQL) == []  # las retiradas no se tocan


async def test_demoting_with_the_journal_down_proceeds_and_promoting_is_503_without_writes(
    owner: _Harness,
) -> None:
    owner.journal.down = True

    demoted = await owner.put(PEER_ADMIN_ID, "role", {"role": "listener"})
    assert demoted.status_code == 204
    assert owner.staged != []

    owner.staged.clear()
    owner.recorded.clear()
    owner.engine.calls.clear()
    owner.engine.order.clear()
    promoted = await owner.put(LISTENER_ID, "role", {"role": "admin"})

    assert promoted.status_code == 503
    assert promoted.json()["code"] == "journal.unavailable"
    assert owner.writes() == []
    assert owner.staged == [] and owner.recorded == []


@pytest.mark.parametrize("role", ["owner", "superuser", ""])
async def test_a_role_that_is_not_assignable_is_400(owner: _Harness, role: str) -> None:
    response = await owner.put(LISTENER_ID, "role", {"role": role})

    assert response.status_code == 400
    assert response.json()["code"] == "users.role_not_assignable"
    assert owner.writes() == []


async def test_assigning_owner_through_a_valid_target_is_400_from_the_rules(owner: _Harness) -> None:
    # La ruta deja pasar `owner` (es un rol conocido): quien lo frena son las reglas de objetivo.
    response = await owner.put(LISTENER_ID, "role", {"role": "owner"})

    assert response.status_code == 400
    assert owner.writes() == []
    assert owner.journal.flushes == 0


async def test_an_admin_cannot_promote_to_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, ADMIN_ID)

    response = await harness.put(LISTENER_ID, "role", {"role": "admin"})

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert harness.writes() == []


@pytest.mark.parametrize(
    ("actor_role", "actor_id", "target", "code"),
    [
        (Role.OWNER, OWNER_ID, OWNER_ID, "users.target_is_self"),
        (Role.ADMIN, ADMIN_ID, ADMIN_ID, "users.target_is_self"),
        (Role.ADMIN, ADMIN_ID, OWNER_ID, "users.target_is_owner"),
        (Role.ADMIN, ADMIN_ID, PEER_ADMIN_ID, "users.target_is_peer_admin"),
    ],
)
async def test_role_target_rules_are_403_and_change_nothing(
    monkeypatch: pytest.MonkeyPatch,
    actor_role: Role,
    actor_id: uuid.UUID,
    target: uuid.UUID,
    code: str,
) -> None:
    harness = _Harness(monkeypatch, actor_role, actor_id)

    response = await harness.put(target, "role", {"role": "listener"})

    assert response.status_code == 403
    assert response.json()["code"] == code
    assert harness.writes() == []
    assert harness.staged == [] and harness.recorded == []
    assert harness.journal.flushes == 0


async def test_a_disabled_target_is_409_for_both_operations(owner: _Harness) -> None:
    role = await owner.put(DISABLED_ID, "role", {"role": "admin"})
    permissions = await owner.put(DISABLED_ID, "permissions", {"revoked": [DOWNLOADS]})

    assert (role.status_code, role.json()["code"]) == (409, "users.target_disabled")
    assert (permissions.status_code, permissions.json()["code"]) == (409, "users.target_disabled")
    assert owner.writes() == []


async def test_the_same_role_is_a_no_op(owner: _Harness) -> None:
    response = await owner.put(LISTENER_ID, "role", {"role": "listener"})

    assert response.status_code == 204
    assert owner.writes() == []
    assert owner.staged == [] and owner.recorded == []
    assert owner.journal.flushes == 0


async def test_a_disabled_actor_under_the_lock_is_403_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # La sesión era válida al entrar; otro Owner desactivó al Admin y confirmó antes de que éste obtuviera el bloqueo.
    monkeypatch.setitem(ROWS, ADMIN_ID, _row(ADMIN_ID, Role.ADMIN, "disabled"))
    harness = _Harness(monkeypatch, Role.ADMIN, ADMIN_ID)

    role = await harness.put(LISTENER_ID, "role", {"role": "listener"})
    permissions = await harness.put(LISTENER_ID, "permissions", {"revoked": []})

    for response in (role, permissions):
        assert response.status_code == 403
        assert response.json()["code"] == "auth.permission_denied"
    assert harness.writes() == []
    assert harness.staged == [] and harness.recorded == []
    assert harness.journal.flushes == 0


async def test_permissions_are_read_on_the_locking_connection(owner: _Harness) -> None:
    store = owner.service._permission_store  # type: ignore[attr-defined]
    seen: list[object] = []
    original = owner.engine.connect

    @asynccontextmanager
    async def spying_connect():  # type: ignore[no-untyped-def]
        async with original() as connection:
            seen.append(connection)
            yield connection

    owner.engine.connect = spying_connect  # type: ignore[method-assign]

    assert (await owner.put(LISTENER_ID, "role", {"role": "admin"})).status_code == 204

    assert len(seen) == 1  # ninguna conexión más del pool dentro de la transacción
    # La ruta también lee los permisos (sin conexión propia); la lectura del servicio es la última.
    assert store.connections[-1] is seen[0]


async def test_a_listener_is_403_before_any_query(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.LISTENER, LISTENER_ID)

    role = await harness.put(DISABLED_ID, "role", {"role": "admin"})
    permissions = await harness.put(DISABLED_ID, "permissions", {"revoked": []})

    assert role.status_code == permissions.status_code == 403
    assert harness.engine.calls == []


@pytest.mark.parametrize("target", [uuid.UUID(int=777), "not-a-uuid"])
async def test_unknown_or_malformed_id_is_404(owner: _Harness, target: object) -> None:
    for what, body in (("role", {"role": "admin"}), ("permissions", {"revoked": []})):
        response = await owner.put(target, what, body)
        assert response.status_code == 404
        assert response.json()["code"] == "users.not_found"
    assert owner.writes() == []


async def test_database_down_is_503_unavailable(owner: _Harness) -> None:
    owner.engine.down = True

    response = await owner.put(LISTENER_ID, "role", {"role": "admin"})

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert owner.journal.flushes == 0


# --- permisos ----------------------------------------------------------------


async def test_revoking_downloads_request_inserts_a_false_row_and_is_restrictive(owner: _Harness) -> None:
    response = await owner.put(LISTENER_ID, "permissions", {"revoked": [DOWNLOADS]})

    assert response.status_code == 204
    assert owner.engine.ran(account_state_write.DELETE_GRANT_SQL) == [
        {"user_id": LISTENER_ID, "permission": DOWNLOADS}
    ]
    assert owner.engine.ran(account_state_write.INSERT_REVOCATION_SQL) == [
        {"user_id": LISTENER_ID, "permission": DOWNLOADS, "now": NOW}
    ]
    # 0061: el INSERT no nombra `granted` (solo hay INSERT por columnas); la fila nace false por el DEFAULT.
    assert "granted" not in str(account_state_write.INSERT_REVOCATION_SQL)
    assert owner.engine.ran(account_state_write.BUMP_VERSION_SQL) == [{"now": NOW, "user_id": LISTENER_ID}]
    assert "permissions_version = permissions_version + 1" in str(account_state_write.BUMP_VERSION_SQL)
    (entry,) = owner.recorded
    assert entry.action is AuditAction.USERS_PERMISSIONS_CHANGE  # type: ignore[attr-defined]
    assert entry.change_summary.as_json() == {  # type: ignore[attr-defined]
        "permissions_revoked_count": 1,
        "permissions_restored_count": 0,
    }
    assert owner.staged == [
        ("permissions_changed", {"revoked": [DOWNLOADS], "restored": []}, LISTENER_ID)
    ]
    assert owner.engine.order[-3:] == ["record", "notify", "stage"]
    assert owner.journal.classes == [KindClass.RESTRICTIVE]
    assert owner.journal.flushes == 1


async def test_restoring_deletes_the_row_without_inserting_and_is_expansive(owner: _Harness) -> None:
    owner.engine.revoked = {DOWNLOADS}

    response = await owner.put(LISTENER_ID, "permissions", {"revoked": []})

    assert response.status_code == 204
    assert owner.engine.ran(account_state_write.DELETE_GRANT_SQL) == [
        {"user_id": LISTENER_ID, "permission": DOWNLOADS}
    ]
    assert owner.engine.ran(account_state_write.INSERT_REVOCATION_SQL) == []
    assert owner.staged == [
        ("permissions_changed", {"revoked": [], "restored": [DOWNLOADS]}, LISTENER_ID)
    ]
    assert owner.journal.classes == [KindClass.EXPANSIVE]


async def test_restoring_with_the_journal_down_is_503_and_writes_nothing(owner: _Harness) -> None:
    owner.engine.revoked = {DOWNLOADS}
    owner.journal.down = True

    response = await owner.put(LISTENER_ID, "permissions", {"revoked": []})

    assert response.status_code == 503
    assert response.json()["code"] == "journal.unavailable"
    assert owner.writes() == [module._SELECT_REVOKED_SQL]
    assert owner.staged == [] and owner.recorded == [] and owner.journal.flushes == 0


async def test_revoking_with_the_journal_down_proceeds(owner: _Harness) -> None:
    owner.journal.down = True

    response = await owner.put(LISTENER_ID, "permissions", {"revoked": [DOWNLOADS]})

    assert response.status_code == 204
    assert owner.staged != []


async def test_the_same_set_is_a_no_op_without_writes_version_audit_or_journal(owner: _Harness) -> None:
    for stored in (set(), {DOWNLOADS}):
        owner.engine.revoked = stored
        response = await owner.put(LISTENER_ID, "permissions", {"revoked": sorted(stored)})
        assert response.status_code == 204

    assert owner.writes() == [module._SELECT_REVOKED_SQL] * 2
    assert owner.staged == [] and owner.recorded == []
    assert owner.journal.classes == [] and owner.journal.flushes == 0


@pytest.mark.parametrize("permission", ["library.read", "users.manage", "owner.transfer"])
async def test_a_permission_outside_the_closed_set_is_400(owner: _Harness, permission: str) -> None:
    response = await owner.put(LISTENER_ID, "permissions", {"revoked": [permission]})

    assert response.status_code == 400
    assert response.json()["code"] == "users.permission_not_revocable"
    assert owner.writes() == [module._SELECT_REVOKED_SQL]
    assert owner.staged == [] and owner.recorded == []


async def test_an_unknown_permission_string_is_400_before_any_query(owner: _Harness) -> None:
    response = await owner.put(LISTENER_ID, "permissions", {"revoked": ["no.existe"]})

    assert response.status_code == 400
    assert response.json()["code"] == "users.permission_not_revocable"
    assert owner.engine.calls == []


async def test_an_actor_who_does_not_hold_the_permission_gets_403_not_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN, ADMIN_ID)

    class _Without(_Store):
        async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
            return EffectivePermissions(
                permissions=ROLE_PACKAGES[Role.ADMIN] - {Permission.DOWNLOADS_REQUEST}, version=1
            )

    harness.service._permission_store = _Without(Role.ADMIN)  # type: ignore[assignment]

    response = await harness.put(LISTENER_ID, "permissions", {"revoked": [DOWNLOADS]})

    assert response.status_code == 403
    assert response.json()["code"] == "users.permission_not_held"
    assert harness.writes() == [module._SELECT_REVOKED_SQL]


async def test_a_mixed_edit_is_expansive_and_blocked_by_a_journal_that_is_down(owner: _Harness) -> None:
    # Con un solo permiso retirable, «mixto» se prueba con el conjunto guardado ya lleno y pedido vacio mas
    # otro retirable no existente: se simula ampliando el conjunto cerrado.
    owner.engine.revoked = {DOWNLOADS}
    owner.journal.down = True
    original = module.check_permission_changes
    module.check_permission_changes = lambda actor, changed: original(  # type: ignore[assignment]
        actor, [Permission.DOWNLOADS_REQUEST]
    )
    try:
        # pide retirar `downloads.queue.read` (nuevo) y devolver `downloads.request`
        response = await owner.put(
            LISTENER_ID, "permissions", {"revoked": [Permission.DOWNLOADS_QUEUE_READ.value]}
        )
    finally:
        module.check_permission_changes = original  # type: ignore[assignment]

    assert response.status_code == 503
    assert response.json()["code"] == "journal.unavailable"
    assert owner.journal.classes == [KindClass.EXPANSIVE]
    assert owner.staged == []


async def test_permission_edits_lock_rows_in_id_order(owner: _Harness) -> None:
    await owner.put(LISTENER_ID, "permissions", {"revoked": [DOWNLOADS]})

    locks = [p["user_id"] for p in owner.engine.ran(module._LOCK_USER_SQL)]  # type: ignore[index]
    assert locks == [OWNER_ID, LISTENER_ID] == sorted(locks)


async def test_a_failing_flush_does_not_undo_the_change(owner: _Harness) -> None:
    async def failing_flush() -> None:
        raise OSError("disco lleno")

    owner.service._journal_flush = failing_flush  # type: ignore[assignment]

    assert (await owner.put(LISTENER_ID, "role", {"role": "admin"})).status_code == 204
