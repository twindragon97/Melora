"""`UserDeletionService` sin base (motor doble que registra el orden de las operaciones).

La integración (borrado real, auditoría, función SQL) es una pieza aparte.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.exc import DBAPIError, OperationalError

from melora.audit.entry import AuditActor
from melora.identity import user_account_deletion as module
from melora.identity.permission_store import EffectivePermissions, UnknownUserError
from melora.identity.permissions import (
    REASON_MISSING_PERMISSION,
    REASON_TARGET_IS_OWNER,
    REASON_TARGET_IS_PEER_ADMIN,
    REASON_TARGET_IS_SELF,
    ROLE_PACKAGES,
    Permission,
    Role,
)
from melora.identity.user_deletion import LastOwnerDeletionError, UserDeletionError
from melora.platform.errors import DatabaseUnavailableError, PersonalizationLockTimeoutError
from melora.platform.security_journal.writer import JournalUnavailable as JournalFailure
from melora.platform.security_journal.writer import KindClass

OWNER_ID = uuid.UUID(int=1)
ADMIN_ID = uuid.UUID(int=2)
LISTENER_ID = uuid.UUID(int=3)
PEER_ADMIN_ID = uuid.UUID(int=5)
UNKNOWN_ID = uuid.UUID(int=77)
SESSION_ID = uuid.UUID(int=99)
TARGET_SESSIONS = [uuid.UUID(int=200 + n) for n in range(2)]


def _row(user_id: uuid.UUID, role: Role, status: str = "active") -> dict:
    return {"id": user_id, "role": role.value, "status": status, "display_name": f"User{user_id.int}"}


ROWS = {
    OWNER_ID: _row(OWNER_ID, Role.OWNER),
    ADMIN_ID: _row(ADMIN_ID, Role.ADMIN),
    PEER_ADMIN_ID: _row(PEER_ADMIN_ID, Role.ADMIN),
    LISTENER_ID: _row(LISTENER_ID, Role.LISTENER),
}


class _Result:
    def __init__(self, row: dict | None = None, rows: list[dict] | None = None) -> None:
        self._row = row
        self._rows = rows or []

    def mappings(self) -> "_Result":
        return self

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._rows)

    def first(self) -> dict | None:
        return self._row


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        self._engine.order.append("begin")
        try:
            yield self
        except BaseException:
            self._engine.order.append("rollback")
            raise
        self._engine.order.append("commit")

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        if self._engine.down:
            raise OperationalError("SELECT", {}, OSError("caida"))
        if statement is module._LOCK_USER_SQL:
            self._engine.order.append("lock")
            self._engine.locked.append(params["user_id"])
            return _Result(self._engine.rows.get(params["user_id"]))
        if statement is module.LIVE_SESSIONS_SQL:
            self._engine.order.append("sessions")
            return _Result(rows=[{"id": sid} for sid in TARGET_SESSIONS])
        raise AssertionError("sentencia inesperada")


class _Engine:
    def __init__(self) -> None:
        self.order: list[str] = []
        self.locked: list[uuid.UUID] = []
        self.user_locked: list[uuid.UUID] = []
        self.down = False
        self.rows = dict(ROWS)

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        self.order.append("connect")
        yield _Connection(self)


class _Store:
    def __init__(self, role: Role, permissions: frozenset[Permission] | None = None) -> None:
        self._permissions = ROLE_PACKAGES[role] if permissions is None else permissions
        self.unknown = False

    async def load(self, user_id, role, *, connection=None):  # type: ignore[no-untyped-def]
        if self.unknown:
            raise UnknownUserError(user_id)
        return EffectivePermissions(permissions=self._permissions, version=1)


class _Harness:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        role: Role,
        permissions: frozenset[Permission] | None = None,
    ) -> None:
        self.engine = _Engine()
        self.store = _Store(role, permissions)
        self.journal_down = False
        self.journal_raises = False
        self.flush_fails = False
        self.deleted: list[dict] = []
        self.notified: tuple | None = None
        self.last_owner = False
        self.delete_raises: Exception | None = None
        self.lock_expires = False

        def preflight(klass: KindClass):  # type: ignore[no-untyped-def]
            self.engine.order.append(f"preflight:{klass.name}")
            if self.journal_raises:
                raise JournalFailure("llavero")
            return JournalFailure("diario") if self.journal_down else None

        async def flush() -> None:
            self.engine.order.append("flush")
            if self.flush_fails:
                raise RuntimeError("disco")

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            return AuditActor.user(user_id=user_id, display_name="Actor", role=role, session_id=session_id)

        async def fake_delete(connection, *, user_id, display_name, role, actor):  # type: ignore[no-untyped-def]
            self.engine.order.append("delete")
            if self.last_owner:
                raise LastOwnerDeletionError("ultimo")
            if self.delete_raises is not None:
                raise self.delete_raises
            self.deleted.append({"user_id": user_id, "role": role, "actor": actor})

        async def fake_notify(connection, user_id, session_ids, reason_code):  # type: ignore[no-untyped-def]
            self.engine.order.append("notify")
            self.notified = (user_id, list(session_ids), reason_code)

        async def fake_gate(connection, *, exclusive):  # type: ignore[no-untyped-def]
            self.engine.order.append("gate:exclusive" if exclusive else "gate:shared")

        async def fake_user_lock(connection, user_id):  # type: ignore[no-untyped-def]
            self.engine.order.append("user_lock")
            self.engine.user_locked.append(user_id)
            if self.lock_expires:
                raise PersonalizationLockTimeoutError("vencida")

        monkeypatch.setattr(module, "acquire_personalization_instance_gate", fake_gate)
        monkeypatch.setattr(module, "acquire_personalization_user_lock", fake_user_lock)
        monkeypatch.setattr(module, "load_audit_actor", fake_actor)
        monkeypatch.setattr(module, "delete_user_in_transaction", fake_delete)
        monkeypatch.setattr(module, "notify_sessions_revoked", fake_notify)
        self.service = module.UserDeletionService(
            engine=self.engine,  # type: ignore[arg-type]
            permission_store=self.store,  # type: ignore[arg-type]
            journal_preflight=preflight,
            journal_flush=flush,
        )

    async def delete(self, actor_id: uuid.UUID, target_id: uuid.UUID):  # type: ignore[no-untyped-def]
        return await self.service.delete(actor_id=actor_id, session_id=SESSION_ID, target_id=target_id)


async def test_borra_en_el_orden_de_la_spec_y_vacia_tras_el_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    result = await harness.delete(ADMIN_ID, LISTENER_ID)

    assert result == module.UserDeleted()
    assert harness.engine.order == [
        "preflight:EXPANSIVE", "connect", "begin", "gate:shared", "user_lock", "lock", "lock", "sessions",
        "delete", "notify", "commit", "flush",
    ]
    # La clave 16 es la del objetivo, no la del actor.
    assert harness.engine.user_locked == [LISTENER_ID]
    # El actor lleva usuario y sesión; las sesiones se recogieron antes de borrar.
    assert harness.deleted[0]["actor"].session_id == SESSION_ID
    assert harness.notified == (LISTENER_ID, TARGET_SESSIONS, module.REVOKE_REASON_ACCOUNT_DELETED)


async def test_si_vence_un_cerrojo_de_personalizacion_es_base_no_disponible_y_no_borra(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.lock_expires = True
    with pytest.raises(DatabaseUnavailableError):
        await harness.delete(ADMIN_ID, LISTENER_ID)
    assert harness.engine.locked == []
    assert harness.deleted == []


async def test_bloquea_actor_y_objetivo_en_orden_de_id(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.OWNER)
    await harness.delete(OWNER_ID, LISTENER_ID)
    assert harness.engine.locked == sorted([OWNER_ID, LISTENER_ID])
    harness = _Harness(monkeypatch, Role.ADMIN)
    await harness.delete(ADMIN_ID, LISTENER_ID)
    assert harness.engine.locked == sorted([ADMIN_ID, LISTENER_ID])


@pytest.mark.parametrize("raises", [False, True])
async def test_diario_caido_no_abre_la_transaccion(monkeypatch: pytest.MonkeyPatch, raises: bool) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.journal_down = not raises
    harness.journal_raises = raises

    result = await harness.delete(ADMIN_ID, LISTENER_ID)

    assert result == module.JournalUnavailable()
    assert harness.engine.order == ["preflight:EXPANSIVE"]
    assert harness.deleted == []


async def test_owner_borra_a_un_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.OWNER)
    assert await harness.delete(OWNER_ID, PEER_ADMIN_ID) == module.UserDeleted()


@pytest.mark.parametrize(
    ("role", "actor_id", "target_id", "reason"),
    [
        (Role.ADMIN, ADMIN_ID, ADMIN_ID, REASON_TARGET_IS_SELF),
        (Role.OWNER, OWNER_ID, OWNER_ID, REASON_TARGET_IS_SELF),
        (Role.ADMIN, ADMIN_ID, OWNER_ID, REASON_TARGET_IS_OWNER),
        (Role.ADMIN, ADMIN_ID, PEER_ADMIN_ID, REASON_TARGET_IS_PEER_ADMIN),
    ],
)
async def test_reglas_de_objetivo(
    monkeypatch: pytest.MonkeyPatch, role: Role, actor_id: uuid.UUID, target_id: uuid.UUID, reason: str
) -> None:
    harness = _Harness(monkeypatch, role)
    result = await harness.delete(actor_id, target_id)

    assert result == module.ActionDenied(reason)
    assert harness.deleted == []
    assert "flush" not in harness.engine.order


async def test_admin_sin_users_delete_es_denegado(monkeypatch: pytest.MonkeyPatch) -> None:
    permissions = ROLE_PACKAGES[Role.ADMIN] - {Permission.USERS_DELETE}
    harness = _Harness(monkeypatch, Role.ADMIN, permissions)
    result = await harness.delete(ADMIN_ID, LISTENER_ID)
    assert result == module.ActionDenied(REASON_MISSING_PERMISSION)
    assert harness.deleted == []


async def test_sin_users_read_el_objetivo_no_es_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    permissions = ROLE_PACKAGES[Role.ADMIN] - {Permission.USERS_READ}
    harness = _Harness(monkeypatch, Role.ADMIN, permissions)
    assert await harness.delete(ADMIN_ID, PEER_ADMIN_ID) == module.TargetNotVisible()
    assert harness.deleted == []


async def test_objetivo_inexistente_no_es_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    assert await harness.delete(ADMIN_ID, UNKNOWN_ID) == module.TargetNotVisible()
    assert harness.deleted == []


async def test_actor_desactivado_entre_validacion_y_bloqueo(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.engine.rows[ADMIN_ID] = _row(ADMIN_ID, Role.ADMIN, "disabled")
    assert await harness.delete(ADMIN_ID, LISTENER_ID) == module.ActionDenied(REASON_MISSING_PERMISSION)
    assert harness.deleted == []


async def test_actor_desconocido_para_el_almacen_de_permisos(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.store.unknown = True
    assert await harness.delete(ADMIN_ID, LISTENER_ID) == module.ActionDenied(REASON_MISSING_PERMISSION)


async def test_ultimo_owner_deshace_y_no_vacia(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.last_owner = True

    result = await harness.delete(ADMIN_ID, LISTENER_ID)

    assert result == module.LastOwner()
    assert "rollback" in harness.engine.order
    assert "commit" not in harness.engine.order
    assert "notify" not in harness.engine.order
    assert "flush" not in harness.engine.order


async def test_fallo_del_vaciado_no_cambia_el_resultado(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.flush_fails = True

    result = await harness.delete(ADMIN_ID, LISTENER_ID)

    assert result == module.UserDeleted()
    assert harness.engine.order[-2:] == ["commit", "flush"]
    assert "RuntimeError" in caplog.text
    assert "disco" not in caplog.text


class _FunctionFailure(Exception):
    """El `orig` de un `DBAPIError` de asyncpg: lleva `sqlstate`."""

    def __init__(self, sqlstate: str) -> None:
        super().__init__("fallo de la funcion")
        self.sqlstate = sqlstate


@pytest.mark.parametrize("sqlstate", ["ME009", "ME011", "ME013"])
async def test_rechazo_de_integridad_de_la_funcion_no_es_base_caida(
    monkeypatch: pytest.MonkeyPatch, sqlstate: str
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.delete_raises = DBAPIError("SELECT", {}, _FunctionFailure(sqlstate))

    result = await harness.delete(ADMIN_ID, LISTENER_ID)

    assert result == module.DeletionRefused(sqlstate)
    assert "commit" not in harness.engine.order
    assert "flush" not in harness.engine.order


async def test_error_de_dbapi_sin_sqlstate_de_la_funcion_sigue_siendo_base_caida(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.delete_raises = DBAPIError("SELECT", {}, _FunctionFailure("08006"))
    with pytest.raises(DatabaseUnavailableError):
        await harness.delete(ADMIN_ID, LISTENER_ID)


async def test_usuario_inexistente_segun_la_funcion_es_objetivo_no_visible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.delete_raises = UserDeletionError("No existe ninguna cuenta")

    assert await harness.delete(ADMIN_ID, LISTENER_ID) == module.TargetNotVisible()
    assert "commit" not in harness.engine.order


async def test_base_caida_es_error_de_disponibilidad_y_no_vacia(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch, Role.ADMIN)
    harness.engine.down = True
    with pytest.raises(DatabaseUnavailableError):
        await harness.delete(ADMIN_ID, LISTENER_ID)
    assert "flush" not in harness.engine.order
