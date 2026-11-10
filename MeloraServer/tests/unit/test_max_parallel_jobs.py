"""M24c-3 S4a: `MaxParallelJobs` con un motor falso.

Lo que depende de Postgres de verdad (el `CHECK` 1..4, el lock contra la reclamación del worker,
el aviso del disparador) es la integración. Aquí: que el mismo valor ni escribe ni audita, que un
cambio real audita `{"from", "to"}` con el actor de quien llama, que el permiso exigido es
`downloads.settings.manage` y que los fallos salen como la excepción que la ruta traduce.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import OperationalError

from melora.acquisition import max_parallel_jobs
from melora.acquisition.max_parallel_jobs import (
    MaxParallelJobs,
    MaxParallelJobsDeniedError,
    is_valid_max_parallel_jobs,
    max_parallel_jobs_body,
)
from melora.audit.entry import AuditAction
from melora.identity.permission_store import EffectivePermissions, UnknownUserError
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.platform.errors import DatabaseUnavailableError

ACTOR_ID = uuid.UUID(int=1)
SESSION_ID = uuid.UUID(int=99)
ACTIVE_ADMIN_ROW = {"role": "admin", "status": "active"}


class _Store:
    def __init__(self, permissions: frozenset[Permission] | Exception | None = None) -> None:
        self.permissions = ROLE_PACKAGES[Role.ADMIN] if permissions is None else permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
        if isinstance(self.permissions, Exception):
            raise self.permissions
        return EffectivePermissions(permissions=self.permissions, version=1)


class _Result:
    def __init__(self, row: object) -> None:
        self._row = row

    def mappings(self) -> _Result:
        return self

    def first(self) -> object:
        return self._row

    def scalar_one(self) -> object:
        return self._row


class _Transaction:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, exc_type: object, *_: object) -> None:
        self._connection.outcome = "rollback" if exc_type else "commit"


class _Connection:
    def __init__(self, current: int, actor_row: dict | str | None = None) -> None:
        self.current = current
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
        if sql.startswith("SELECT max_parallel_jobs"):
            return _Result(self.current)
        if sql.startswith("UPDATE"):
            self.update_params.append(params)
        return _Result(None)

    @property
    def updates(self) -> list[str]:
        return [sql for sql in self.statements if sql.startswith("UPDATE")]


class _Engine:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    def connect(self) -> _Engine:
        return self

    async def __aenter__(self) -> _Connection:
        return self._connection

    async def __aexit__(self, *_: object) -> None:
        return None


@pytest.fixture
def audited(monkeypatch: pytest.MonkeyPatch) -> list:
    entries: list = []

    async def load_actor(connection: object, *, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
        return f"actor:{user_id}"

    async def record(connection: object, entry: object) -> None:
        entries.append(entry)

    monkeypatch.setattr(max_parallel_jobs, "load_audit_actor", load_actor)
    monkeypatch.setattr(max_parallel_jobs, "record", record)
    monkeypatch.setattr(max_parallel_jobs, "AuditEntry", lambda **fields: fields)
    return entries


def _service(
    current: int, *, actor_row: dict | str | None = None, store: _Store | None = None
) -> tuple[MaxParallelJobs, _Connection]:
    connection = _Connection(current, actor_row)
    return MaxParallelJobs(_Engine(connection), store or _Store()), connection  # type: ignore[arg-type]


async def _change(service: MaxParallelJobs, value: int) -> int:
    return await service.change(value=value, actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID)


async def test_a_new_value_updates_audits_from_and_to_as_the_caller_and_commits(audited: list) -> None:
    service, connection = _service(2)

    result = await _change(service, 3)

    assert result == 3
    assert connection.update_params == [{"value": 3}]
    assert len(audited) == 1
    assert audited[0]["action"] is AuditAction.DOWNLOADS_MAX_PARALLEL_JOBS_CHANGED
    assert audited[0]["actor"] == f"actor:{ACTOR_ID}"
    detail = audited[0]["change_summary"].as_json()
    assert detail == {"from": 2, "to": 3}
    assert type(detail["from"]) is int and type(detail["to"]) is int
    assert connection.outcome == "commit"


async def test_the_same_value_is_returned_without_an_update_or_an_audit_entry(audited: list) -> None:
    service, connection = _service(3)

    result = await _change(service, 3)

    assert result == 3
    assert connection.updates == []
    assert audited == []
    assert connection.outcome == "commit"


async def test_the_lock_timeout_comes_first_then_the_actor_lock_then_the_scheduler_lock(
    audited: list,
) -> None:
    service, connection = _service(1)

    await _change(service, 2)

    order = [
        next(i for i, sql in enumerate(connection.statements) if marker(sql))
        for marker in (
            lambda sql: "lock_timeout" in sql,
            lambda sql: "FROM app_user" in sql,
            lambda sql: "FROM acquisition_scheduler" in sql,
            lambda sql: sql.startswith("UPDATE"),
        )
    ]
    assert order == sorted(order) and len(set(order)) == 4
    assert "FOR UPDATE" in connection.statements[order[1]]
    assert "FOR UPDATE" in connection.statements[order[2]]


def test_the_update_touches_only_the_value_of_the_singleton_row() -> None:
    sql = str(max_parallel_jobs._UPDATE_SQL)

    assert "SET max_parallel_jobs = :value" in sql
    assert "id = 1" in sql
    assert "brake_" not in sql and "admin_paused" not in sql
    assert "5s" in str(max_parallel_jobs._SET_LOCK_TIMEOUT)


@pytest.mark.parametrize(
    ("actor_row", "permissions"),
    [
        ("missing", None),
        ({"role": "admin", "status": "disabled"}, None),
        (None, frozenset()),
        (None, frozenset({Permission.DOWNLOADS_QUEUE_MANAGE})),
        (None, UnknownUserError("gone")),
    ],
    ids=["actor-deleted", "actor-disabled", "lost-settings-manage", "queue-manage-is-not-enough", "store-lost-user"],
)
async def test_an_actor_who_lost_access_inside_the_transaction_changes_and_audits_nothing(
    audited: list, actor_row: dict | str | None, permissions: object
) -> None:
    service, connection = _service(2, actor_row=actor_row, store=_Store(permissions))  # type: ignore[arg-type]

    with pytest.raises(MaxParallelJobsDeniedError):
        await _change(service, 3)

    assert connection.updates == []
    assert audited == []
    assert connection.outcome == "rollback"


async def test_an_audit_failure_is_unavailable_and_the_transaction_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def load_actor(connection: object, *, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
        return "actor"

    async def failing_record(connection: object, entry: object) -> None:
        raise OperationalError("INSERT audit_event", {}, Exception("boom"))

    monkeypatch.setattr(max_parallel_jobs, "load_audit_actor", load_actor)
    monkeypatch.setattr(max_parallel_jobs, "record", failing_record)
    monkeypatch.setattr(max_parallel_jobs, "AuditEntry", lambda **fields: fields)
    service, connection = _service(2)

    with pytest.raises(DatabaseUnavailableError):
        await _change(service, 3)

    assert connection.outcome == "rollback"


async def test_a_lock_timeout_on_the_scheduler_row_is_unavailable() -> None:
    class _LockTimeout(_Connection):
        async def execute(self, statement: object, params: dict | None = None) -> _Result:
            if str(statement).startswith("SELECT max_parallel_jobs"):
                raise OperationalError("SELECT ... FOR UPDATE", {}, Exception("55P03"))
            return await super().execute(statement, params)

    connection = _LockTimeout(2)

    with pytest.raises(DatabaseUnavailableError):
        await MaxParallelJobs(_Engine(connection), _Store()).change(  # type: ignore[arg-type]
            value=3, actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID
        )

    assert connection.outcome == "rollback"


@pytest.mark.parametrize("value", [1, 2, 3, 4])
def test_the_values_inside_the_range_are_valid(value: int) -> None:
    assert is_valid_max_parallel_jobs(value)


@pytest.mark.parametrize("value", [0, 5, -1, 3.0, 3.5, "3", True, False, None, [3], {"value": 3}])
def test_everything_else_is_invalid_including_booleans_and_whole_floats(value: object) -> None:
    assert not is_valid_max_parallel_jobs(value)


def test_the_body_reports_the_value_and_the_limit() -> None:
    assert max_parallel_jobs_body(3) == {"max_parallel_jobs": 3, "max_parallel_jobs_limit": 4}
