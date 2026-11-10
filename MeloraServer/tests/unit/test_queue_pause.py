"""M24c-2 S3b-1: `QueuePause` con un motor falso.

Lo que depende de Postgres de verdad (que la segunda pausa no reescribe `paused_at`, el
`lock_timeout` contra la reclamación del worker, el `LEFT JOIN` con un usuario borrado) es
la integración. Aquí: que la guarda está en el SQL, que sólo una transición real audita, que
un fallo de auditoría o de base sale como `DatabaseUnavailableError`, y la forma del estado.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import OperationalError

from melora.acquisition import queue_pause
from melora.acquisition.queue_pause import (
    PausedBy,
    QueuePause,
    QueuePauseDeniedError,
    QueuePauseState,
    queue_pause_body,
)
from melora.audit.entry import AuditAction, ChangeSummary
from melora.identity.permission_store import EffectivePermissions, UnknownUserError
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.platform.errors import DatabaseUnavailableError

NOW = datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)
ACTOR_ID = uuid.UUID(int=1)
SESSION_ID = uuid.UUID(int=99)


ACTIVE_ADMIN_ROW = {"role": "admin", "status": "active"}


class _Store:
    """Doble de `PermissionStore.load`: anota la conexión recibida y devuelve `permissions`."""

    def __init__(self, permissions: frozenset[Permission] | Exception | None = None) -> None:
        self.permissions = ROLE_PACKAGES[Role.ADMIN] if permissions is None else permissions
        self.calls: list[tuple[uuid.UUID, Role, object]] = []

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        self.calls.append((user_id, role, connection))
        if isinstance(self.permissions, Exception):
            raise self.permissions
        return EffectivePermissions(permissions=self.permissions, version=1)


class _Result:
    def __init__(self, row: dict | None) -> None:
        self._row = row

    def mappings(self) -> _Result:
        return self

    def first(self) -> dict | None:
        return self._row

    def one(self) -> dict:
        assert self._row is not None
        return self._row


class _Transaction:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, exc_type: object, *_: object) -> None:
        self._connection.outcome = "rollback" if exc_type else "commit"


class _Connection:
    """`transition` es lo que devuelve el `UPDATE` (None = 0 filas); `state` el `SELECT` final."""

    def __init__(self, transition: dict | None, state: dict, actor_row: dict | None = None) -> None:
        self.transition = transition
        self.state = state
        self.actor_row = ACTIVE_ADMIN_ROW if actor_row is None else actor_row
        self.statements: list[str] = []
        self.update_params: list[dict | None] = []
        self.outcome = "open"

    def begin(self) -> _Transaction:
        return _Transaction(self)

    async def execute(self, statement: object, params: dict | None = None) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        if sql.startswith("SELECT role, status FROM app_user"):
            return _Result(None if self.actor_row == "missing" else self.actor_row)
        if sql.startswith("UPDATE"):
            self.update_params.append(params)
            return _Result(self.transition)
        if sql.startswith("SELECT s.admin_paused_at"):
            return _Result(self.state)
        return _Result(None)


class _Engine:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    def connect(self) -> _Engine:
        return self

    async def __aenter__(self) -> _Connection:
        return self._connection

    async def __aexit__(self, *_: object) -> None:
        return None


def _state_row(*, paused: bool, exists: bool = True) -> dict:
    return {
        "admin_paused_at": NOW if paused else None,
        "admin_paused_by": ACTOR_ID if paused else None,
        "display_name": "Joel" if exists else None,
        "actor_exists": exists,
    }


@pytest.fixture
def audited(monkeypatch: pytest.MonkeyPatch) -> list:
    entries: list = []

    async def load_actor(connection: object, *, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
        return f"actor:{user_id}"

    async def record(connection: object, entry: object) -> None:
        entries.append(entry)

    monkeypatch.setattr(queue_pause, "load_audit_actor", load_actor)
    monkeypatch.setattr(queue_pause, "record", record)
    return entries


def _service(
    transition: dict | None,
    state: dict,
    *,
    actor_row: dict | str | None = None,
    store: _Store | None = None,
) -> tuple[QueuePause, _Connection]:
    connection = _Connection(transition, state, actor_row)  # type: ignore[arg-type]
    return QueuePause(_Engine(connection), store or _Store()), connection  # type: ignore[arg-type]


async def test_pause_writes_one_entry_without_detail_and_commits(audited: list, monkeypatch) -> None:
    monkeypatch.setattr(queue_pause, "AuditEntry", lambda **fields: fields)
    service, connection = _service({"admin_paused_at": NOW}, _state_row(paused=True))

    state = await service.pause(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)

    assert state == QueuePauseState(paused_at=NOW, paused_by=PausedBy(ACTOR_ID, "Joel"))
    assert len(audited) == 1
    assert audited[0]["action"] is AuditAction.DOWNLOADS_QUEUE_PAUSED
    assert audited[0]["change_summary"].as_json() == {}
    assert connection.outcome == "commit"


async def test_resume_audits_the_pause_length_as_an_integer(audited: list, monkeypatch) -> None:
    monkeypatch.setattr(queue_pause, "AuditEntry", lambda **fields: fields)
    service, _ = _service({"paused_for_s": 312}, _state_row(paused=False))

    state = await service.resume(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)

    assert state == QueuePauseState(paused_at=None, paused_by=None)
    assert audited[0]["action"] is AuditAction.DOWNLOADS_QUEUE_RESUMED
    detail = audited[0]["change_summary"].as_json()
    assert detail == {"paused_for_s": 312}
    assert type(detail["paused_for_s"]) is int


def test_the_resume_summary_coerces_and_rejects_nothing_but_integers() -> None:
    assert ChangeSummary.queue_resumed(7).as_json() == {"paused_for_s": 7}
    with pytest.raises(TypeError):
        ChangeSummary.queue_resumed("7")  # type: ignore[arg-type]


@pytest.mark.parametrize("method", ["pause", "resume"])
async def test_a_no_op_neither_audits_nor_fails_and_reports_the_current_state(
    audited: list, method: str
) -> None:
    service, connection = _service(None, _state_row(paused=True))

    state = await getattr(service, method)(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)

    assert audited == []
    assert state.paused_at == NOW
    assert connection.outcome == "commit"


def test_the_updates_carry_their_own_guard_and_touch_nothing_else() -> None:
    pause_sql = str(queue_pause._PAUSE_SQL)
    resume_sql = str(queue_pause._RESUME_SQL)

    assert "admin_paused_at IS NULL" in pause_sql
    assert "s.admin_paused_at IS NOT NULL" in resume_sql
    for sql in (pause_sql, resume_sql):
        assert "id = 1" in sql
        assert "brake_" not in sql
        assert "user_scheduler_state" not in sql
    assert "5s" in str(queue_pause._SET_LOCK_TIMEOUT)


async def test_the_lock_timeout_is_set_before_the_update(audited: list, monkeypatch) -> None:
    monkeypatch.setattr(queue_pause, "AuditEntry", lambda **fields: fields)
    service, connection = _service({"admin_paused_at": NOW}, _state_row(paused=True))

    await service.pause(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)

    assert connection.statements[0].startswith("SET LOCAL lock_timeout")
    assert connection.statements[-2].startswith("UPDATE")


@pytest.mark.parametrize("method", ["pause", "resume"])
async def test_the_actor_row_is_locked_before_the_scheduler_update(audited: list, method: str) -> None:
    service, connection = _service({"admin_paused_at": NOW, "paused_for_s": 1}, _state_row(paused=True))

    await getattr(service, method)(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)

    lock_at = next(i for i, sql in enumerate(connection.statements) if "FROM app_user" in sql)
    update_at = next(i for i, sql in enumerate(connection.statements) if sql.startswith("UPDATE"))
    assert lock_at < update_at
    assert "FOR UPDATE" in connection.statements[lock_at]


@pytest.mark.parametrize("method", ["pause", "resume"])
async def test_the_update_and_the_audit_carry_the_caller_as_actor(
    audited: list, monkeypatch, method: str
) -> None:
    monkeypatch.setattr(queue_pause, "AuditEntry", lambda **fields: fields)
    store = _Store()
    service, connection = _service({"admin_paused_at": NOW, "paused_for_s": 1}, _state_row(paused=True), store=store)

    await getattr(service, method)(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)

    assert connection.update_params == [{"actor": ACTOR_ID}]
    assert audited[0]["actor"] == f"actor:{ACTOR_ID}"
    assert [(user_id, role) for user_id, role, _ in store.calls] == [(ACTOR_ID, Role.ADMIN)]
    assert store.calls[0][2] is connection


@pytest.mark.parametrize("method", ["pause", "resume"])
@pytest.mark.parametrize(
    ("actor_row", "permissions"),
    [
        ("missing", None),
        ({"role": "admin", "status": "disabled"}, None),
        (None, frozenset()),
        (None, UnknownUserError("gone")),
    ],
    ids=["actor-deleted", "actor-disabled", "lost-manage", "store-lost-user"],
)
async def test_an_actor_who_lost_access_inside_the_transaction_changes_and_audits_nothing(
    audited: list, method: str, actor_row: dict | str | None, permissions: object
) -> None:
    service, connection = _service(
        {"admin_paused_at": NOW, "paused_for_s": 1},
        _state_row(paused=True),
        actor_row=actor_row,
        store=_Store(permissions),  # type: ignore[arg-type]
    )

    with pytest.raises(QueuePauseDeniedError):
        await getattr(service, method)(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)

    assert not any(sql.startswith("UPDATE") for sql in connection.statements)
    assert audited == []
    assert connection.outcome == "rollback"


async def test_an_audit_failure_is_unavailable_and_the_transaction_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def load_actor(connection: object, *, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
        return "actor"

    async def failing_record(connection: object, entry: object) -> None:
        raise OperationalError("INSERT audit_event", {}, Exception("boom"))

    monkeypatch.setattr(queue_pause, "load_audit_actor", load_actor)
    monkeypatch.setattr(queue_pause, "record", failing_record)
    monkeypatch.setattr(queue_pause, "AuditEntry", lambda **fields: fields)
    service, connection = _service({"admin_paused_at": NOW}, _state_row(paused=True))

    with pytest.raises(DatabaseUnavailableError):
        await service.pause(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)

    assert connection.outcome == "rollback"


async def test_a_lock_timeout_on_the_update_is_unavailable() -> None:
    class _LockTimeout(_Connection):
        async def execute(self, statement: object, params: dict | None = None) -> _Result:
            if str(statement).startswith("UPDATE"):
                raise OperationalError("UPDATE acquisition_scheduler", {}, Exception("55P03"))
            return await super().execute(statement, params)

    connection = _LockTimeout(None, _state_row(paused=False))

    with pytest.raises(DatabaseUnavailableError):
        await QueuePause(_Engine(connection), _Store()).pause(  # type: ignore[arg-type]
            actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID
        )

    assert connection.outcome == "rollback"


def test_the_pause_body_has_the_documented_three_shapes() -> None:
    running = QueuePauseState(paused_at=None, paused_by=None)
    by_admin = QueuePauseState(paused_at=NOW, paused_by=PausedBy(ACTOR_ID, "Joel"))
    by_deleted = QueuePauseState(paused_at=NOW, paused_by=PausedBy(ACTOR_ID, None))

    assert queue_pause_body(running) == {"paused": False, "paused_at": None, "paused_by": None}
    assert queue_pause_body(by_admin)["paused_by"] == {"user_id": str(ACTOR_ID), "display_name": "Joel"}
    assert queue_pause_body(by_deleted)["paused_by"] == {"deleted": True}


async def test_state_of_a_row_whose_actor_has_no_row_reports_deleted() -> None:
    service, _ = _service(None, _state_row(paused=True, exists=False))

    state = await service.pause(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)

    assert state.paused_by == PausedBy(ACTOR_ID, None)
