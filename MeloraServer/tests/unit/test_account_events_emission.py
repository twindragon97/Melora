"""M24a-2 S5: las operaciones de cuenta emiten sus avisos `pg_notify` (ADR-0039 §7), dentro de la transacción.

Conexión falsa que anota cada sentencia y los límites de la transacción. No hay base de datos: se comprueba que
el aviso se ejecuta entre BEGIN y COMMIT, antes del `stage` del diario, con la carga correcta y sin datos
personales. Las filas de prueba tienen la forma de las que devuelve la base (`mappings()`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from melora.identity import password_change, sessions, user_access_change, user_status_change
from melora.identity.account_events_notify import (
    ACCOUNT_EVENTS_CHANNEL,
    notify_sessions_revoked,
)
from melora.identity.permissions import Permission, Role

ACTOR = UUID("00000000-0000-0000-0000-0000000000a1")
TARGET = UUID("00000000-0000-0000-0000-0000000000b2")
ACTOR_SESSION = uuid4()
SESSION_A = uuid4()
SESSION_B = uuid4()


class FakeRows:
    def __init__(self, rows: list[dict], rowcount: int | None = None) -> None:
        self._rows = rows
        self.rowcount = len(rows) if rowcount is None else rowcount

    def mappings(self) -> "FakeRows":
        return self

    def __iter__(self):
        return iter(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self) -> list[dict]:
        return list(self._rows)


class FakeTransaction:
    def __init__(self, log: list) -> None:
        self._log = log

    async def __aenter__(self) -> None:
        self._log.append(("begin",))

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self._log.append(("rollback",) if exc_type else ("commit",))


class FakeConnection:
    """`script(sql, params)` devuelve las filas de cada sentencia."""

    def __init__(self, script) -> None:
        self.log: list = []
        self._script = script

    def begin(self) -> FakeTransaction:
        return FakeTransaction(self.log)

    async def execute(self, statement, params=None) -> FakeRows:
        sql = str(statement)
        self.log.append(("sql", sql, dict(params or {})))
        return self._script(sql, dict(params or {}))

    async def __aenter__(self) -> "FakeConnection":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class FakeEngine:
    def __init__(self, script) -> None:
        self.connection = FakeConnection(script)

    def connect(self) -> FakeConnection:
        return self.connection


def notifications(connection: FakeConnection) -> list[dict]:
    """Los parámetros de cada `pg_notify` ejecutado, en orden."""
    return [
        entry[2]
        for entry in connection.log
        if entry[0] == "sql" and "pg_notify" in entry[1]
    ]


def markers(connection: FakeConnection) -> list[str]:
    """begin / commit / stage / notify, en orden, para comprobar posiciones relativas."""
    result = []
    for entry in connection.log:
        if entry[0] == "sql" and "pg_notify" in entry[1]:
            result.append("notify:" + entry[2]["event_type"])
        elif entry[0] != "sql":
            result.append(entry[0])
    return result


def user_script(*, target_role: str, target_status: str, revoked_sessions=(), stored_revoked=()):
    rows = {
        ACTOR: {"id": ACTOR, "role": "owner", "status": "active", "display_name": "Ada Secreta"},
        TARGET: {
            "id": TARGET,
            "role": target_role,
            "status": target_status,
            "display_name": "Bob Secreto",
        },
    }

    def script(sql: str, params: dict) -> FakeRows:
        if "FROM invitation" in sql:  # invitaciones pendientes del emisor (A4): ninguna
            return FakeRows([])
        if "FOR UPDATE" in sql:
            return FakeRows([rows[params["user_id"]]])
        if "RETURNING id" in sql:
            return FakeRows([{"id": session_id} for session_id in revoked_sessions])
        if "SELECT permission FROM user_permission_grant" in sql:
            return FakeRows([{"permission": permission} for permission in stored_revoked])
        return FakeRows([])

    return script


class FakePermissionStore:
    async def load(self, user_id: UUID, role: Role, *, connection: object = None) -> SimpleNamespace:
        return SimpleNamespace(permissions=frozenset(Permission))


def patch_audit(monkeypatch: pytest.MonkeyPatch, module, connection_log_holder: FakeEngine) -> None:
    async def fake_actor(connection, *, user_id, session_id):
        return None

    async def fake_record(connection, entry) -> None:
        connection.log.append(("audit",))

    async def fake_stage(connection, kind, payload, *, user_id) -> None:
        connection.log.append(("stage",))

    monkeypatch.setattr(module, "load_audit_actor", fake_actor)
    monkeypatch.setattr(module, "record", fake_record)
    monkeypatch.setattr(module, "stage", fake_stage)
    monkeypatch.setattr(module, "AuditEntry", lambda **fields: SimpleNamespace(**fields))


def status_service(engine: FakeEngine) -> user_status_change.UserStatusService:
    return user_status_change.UserStatusService(
        engine=engine,  # type: ignore[arg-type]
        permission_store=FakePermissionStore(),  # type: ignore[arg-type]
        journal_preflight=lambda klass: None,
        journal_flush=_noop_flush,
    )


def access_service(engine: FakeEngine) -> user_access_change.UserAccessService:
    return user_access_change.UserAccessService(
        engine=engine,  # type: ignore[arg-type]
        permission_store=FakePermissionStore(),  # type: ignore[arg-type]
        journal_preflight=lambda klass: None,
        journal_flush=_noop_flush,
    )


async def _noop_flush() -> None:
    return None


def assert_no_personal_data(payloads: list[dict]) -> None:
    text = repr(payloads)
    for secret in ("Ada Secreta", "Bob Secreto", "owner", "listener", "@"):
        assert secret not in text


# --- desactivar / reactivar ---------------------------------------------------------------------------------


async def test_desactivar_avisa_estado_y_cada_sesion_dentro_de_la_transaccion(monkeypatch) -> None:
    engine = FakeEngine(
        user_script(target_role="listener", target_status="active", revoked_sessions=[SESSION_A, SESSION_B])
    )
    patch_audit(monkeypatch, user_status_change, engine)

    result = await status_service(engine).disable(
        actor_id=ACTOR, session_id=ACTOR_SESSION, target_id=TARGET
    )

    assert isinstance(result, user_status_change.StatusChanged)
    assert markers(engine.connection)[-5:] == [
        "audit",
        "notify:account.status_changed",
        "notify:session.revoked",
        "stage",
        "commit",
    ]
    status_params, sessions_params = notifications(engine.connection)
    assert status_params["channel"] == ACCOUNT_EVENTS_CHANNEL
    assert status_params["user_id"] == str(TARGET)
    assert sessions_params["user_id"] == str(TARGET)
    assert sessions_params["reason_code"] == "account_disabled"
    assert sessions_params["session_ids"] == [str(SESSION_A), str(SESSION_B)]
    assert_no_personal_data([status_params, sessions_params])


async def test_desactivar_sin_sesiones_vivas_solo_avisa_del_estado(monkeypatch) -> None:
    engine = FakeEngine(user_script(target_role="listener", target_status="active"))
    patch_audit(monkeypatch, user_status_change, engine)

    await status_service(engine).disable(actor_id=ACTOR, session_id=ACTOR_SESSION, target_id=TARGET)

    assert [p["event_type"] for p in notifications(engine.connection)] == ["account.status_changed"]


async def test_reactivar_avisa_el_cambio_de_version_de_permisos(monkeypatch) -> None:
    engine = FakeEngine(user_script(target_role="listener", target_status="disabled"))
    patch_audit(monkeypatch, user_status_change, engine)

    result = await status_service(engine).enable(
        actor_id=ACTOR, session_id=ACTOR_SESSION, target_id=TARGET
    )

    assert isinstance(result, user_status_change.StatusChanged)
    assert markers(engine.connection)[-4:] == ["audit", "notify:account.permissions_changed", "stage", "commit"]
    (params,) = notifications(engine.connection)
    assert params["user_id"] == TARGET
    assert_no_personal_data([params])


async def test_una_desactivacion_denegada_no_avisa(monkeypatch) -> None:
    # Desactivar a una cuenta ya desactivada está denegado por las reglas de objetivo.
    engine = FakeEngine(user_script(target_role="listener", target_status="disabled"))
    patch_audit(monkeypatch, user_status_change, engine)

    result = await status_service(engine).disable(
        actor_id=ACTOR, session_id=ACTOR_SESSION, target_id=TARGET
    )

    assert isinstance(result, user_status_change.ActionDenied)
    assert notifications(engine.connection) == []


# --- rol y permisos -----------------------------------------------------------------------------------------


async def test_cambiar_el_rol_avisa_antes_del_diario(monkeypatch) -> None:
    engine = FakeEngine(user_script(target_role="listener", target_status="active"))
    patch_audit(monkeypatch, user_access_change, engine)

    result = await access_service(engine).change_role(
        actor_id=ACTOR, session_id=ACTOR_SESSION, target_id=TARGET, new_role=Role.ADMIN
    )

    assert isinstance(result, user_access_change.AccessChanged) and result.changed
    assert markers(engine.connection)[-4:] == ["audit", "notify:account.permissions_changed", "stage", "commit"]
    assert_no_personal_data(notifications(engine.connection))


async def test_el_mismo_rol_es_un_no_op_y_no_avisa(monkeypatch) -> None:
    engine = FakeEngine(user_script(target_role="admin", target_status="active"))
    patch_audit(monkeypatch, user_access_change, engine)

    result = await access_service(engine).change_role(
        actor_id=ACTOR, session_id=ACTOR_SESSION, target_id=TARGET, new_role=Role.ADMIN
    )

    assert isinstance(result, user_access_change.AccessChanged) and not result.changed
    assert notifications(engine.connection) == []


async def test_editar_permisos_avisa_y_sin_diferencia_no_avisa(monkeypatch) -> None:
    engine = FakeEngine(user_script(target_role="listener", target_status="active"))
    patch_audit(monkeypatch, user_access_change, engine)
    changed = await access_service(engine).change_permissions(
        actor_id=ACTOR,
        session_id=ACTOR_SESSION,
        target_id=TARGET,
        revoked=frozenset({Permission.DOWNLOADS_REQUEST}),
    )
    assert isinstance(changed, user_access_change.AccessChanged) and changed.changed
    assert markers(engine.connection)[-4:] == ["audit", "notify:account.permissions_changed", "stage", "commit"]

    same = FakeEngine(user_script(target_role="listener", target_status="active"))
    patch_audit(monkeypatch, user_access_change, same)
    unchanged = await access_service(same).change_permissions(
        actor_id=ACTOR, session_id=ACTOR_SESSION, target_id=TARGET, revoked=frozenset()
    )
    assert isinstance(unchanged, user_access_change.AccessChanged) and not unchanged.changed
    assert notifications(same.connection) == []


# --- sesiones -----------------------------------------------------------------------------------------------


class FakeHasher:
    def hash_sync(self, password: str) -> str:
        return "decoy"

    async def hash(self, password: str) -> str:
        return "new-hash"

    async def verify(self, password: str, password_hash: str) -> bool:
        # Solo la actual ("x") coincide con el hash guardado; la nueva es otra contraseña.
        return password == "x"


async def test_cambiar_la_contrasena_avisa_de_las_otras_sesiones(monkeypatch) -> None:
    def script(sql: str, params: dict) -> FakeRows:
        if "password_hash, status FROM app_user" in sql:
            return FakeRows([{"password_hash": "old-hash", "status": "active"}])
        if "SET reauth_at" in sql:
            return FakeRows([], rowcount=1)
        if "RETURNING id" in sql:
            return FakeRows([{"id": SESSION_A}, {"id": SESSION_B}])
        return FakeRows([])

    engine = FakeEngine(script)
    patch_audit(monkeypatch, password_change, engine)
    service = password_change.PasswordChangeService(
        engine=engine,  # type: ignore[arg-type]
        hasher=FakeHasher(),  # type: ignore[arg-type]
        instance_name="melora",
        journal_preflight=lambda: None,
        journal_flush=_noop_flush,
    )

    result = await service.change_password(
        user_id=TARGET,
        session_id=ACTOR_SESSION,
        current_password="x",
        new_password="correct-horse-battery-staple-91",
    )

    assert isinstance(result, password_change.PasswordChanged)
    assert markers(engine.connection)[-4:] == ["notify:session.revoked", "audit", "stage", "commit"]
    (params,) = notifications(engine.connection)
    assert params["user_id"] == str(TARGET)
    assert params["reason_code"] == "password_changed"
    assert params["session_ids"] == [str(SESSION_A), str(SESSION_B)]


async def test_cerrar_las_demas_sesiones_avisa_de_cada_una_y_sin_ninguna_no_avisa() -> None:
    def script(sql: str, params: dict) -> FakeRows:
        if "UPDATE session" in sql:
            return FakeRows([{"id": SESSION_A}])
        return FakeRows([])

    engine = FakeEngine(script)
    count = await sessions.revoke_sessions_for_user(
        engine,  # type: ignore[arg-type]
        TARGET,
        "user_revoked_others",
        except_session_id=ACTOR_SESSION,
    )
    assert count == 1
    (params,) = notifications(engine.connection)
    assert params["reason_code"] == "user_revoked_others"
    assert params["session_ids"] == [str(SESSION_A)]
    assert markers(engine.connection)[-2:] == ["notify:session.revoked", "commit"]

    empty = FakeEngine(lambda sql, params: FakeRows([]))
    assert await sessions.revoke_sessions_for_user(empty, TARGET, "user_revoked_all") == 0  # type: ignore[arg-type]
    assert notifications(empty.connection) == []


async def test_revocar_una_sesion_avisa_solo_si_esta_llamada_la_revoco(monkeypatch) -> None:
    async def fake_audit(connection, **fields) -> None:
        connection.log.append(("audit",))

    monkeypatch.setattr(sessions, "_audit_user_revocation", fake_audit)

    def script_for(revoked_rowcount: int):
        def script(sql: str, params: dict) -> FakeRows:
            if "SELECT" in sql:
                return FakeRows([{"id": SESSION_A}])
            if "UPDATE session SET" in sql:
                return FakeRows([], rowcount=revoked_rowcount)
            return FakeRows([])

        return script

    engine = FakeEngine(script_for(1))
    outcome = await sessions.SessionService(engine=engine).revoke_one(  # type: ignore[arg-type]
        user_id=TARGET, session_id=SESSION_A, requester_session_id=ACTOR_SESSION
    )
    assert isinstance(outcome, sessions.SessionRevoked)
    (params,) = notifications(engine.connection)
    assert params["reason_code"] == "user_revoked"
    assert params["session_ids"] == [str(SESSION_A)]

    already = FakeEngine(script_for(0))
    await sessions.SessionService(engine=already).revoke_one(  # type: ignore[arg-type]
        user_id=TARGET, session_id=SESSION_A, requester_session_id=ACTOR_SESSION
    )
    assert notifications(already.connection) == []


async def test_un_codigo_de_revocacion_desconocido_no_se_emite_ni_deshace_la_revocacion(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def script(sql: str, params: dict) -> FakeRows:
        if "RETURNING id" in sql:
            return FakeRows([{"id": SESSION_A}])
        return FakeRows([])

    engine = FakeEngine(script)
    with caplog.at_level("ERROR", logger="melora.identity.account_events_notify"):
        revoked = await sessions._revoke_sessions_for_user(
            engine,  # type: ignore[arg-type]
            TARGET,
            "nombre=bob",
            None,
            datetime(2026, 11, 7, tzinfo=timezone.utc),
            None,
        )

    assert revoked == 1
    assert engine.connection.log[-1] == ("commit",)
    assert notifications(engine.connection) == []
    assert [record.getMessage() for record in caplog.records if "fuera del conjunto" in record.getMessage()]
    assert "nombre=bob" not in caplog.text
