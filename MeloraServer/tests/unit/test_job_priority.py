"""M24c-7 S8c: `JobPriority` con un motor falso.

Lo que depende de Postgres (el lock real, el grant de la 0068, que las versiones de descarga no se
muevan) es la integración. Aquí: el orden de las sentencias, el 404 sin filtrar la pausa privada,
el 409 de subir un job que ya descarga, la idempotencia y que sólo se escribe `admin_priority`.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import OperationalError

from melora.acquisition import job_priority
from melora.acquisition.job_priority import (
    JobNotFoundError,
    JobNotQueuedError,
    JobPriority,
    JobPriorityDeniedError,
    JobPriorityResult,
)
from melora.audit.entry import AuditAction, AuditResourceType
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.platform.errors import DatabaseUnavailableError

ACTOR_ID = uuid.UUID(int=1)
SESSION_ID = uuid.UUID(int=99)
JOB_ID = uuid.UUID(int=7)
ACTIVE_ADMIN_ROW = {"role": "admin", "status": "active"}


class _Store:
    def __init__(self, permissions: frozenset[Permission] | None = None) -> None:
        self.permissions = ROLE_PACKAGES[Role.ADMIN] if permissions is None else permissions

    async def load(self, user_id: uuid.UUID, role: Role, *, connection: object = None) -> EffectivePermissions:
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
    """`job` es `None` (no existe) o `(state, admin_priority)`; `requesters` los estados de job_requester."""

    def __init__(
        self,
        job: tuple[str, int | None] | None,
        requesters: tuple[str, ...] = ("active",),
        actor_row: dict | str | None = None,
    ) -> None:
        self.job = job
        self.requesters = requesters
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
        if sql.startswith("SELECT state, admin_priority"):
            if self.job is None:
                return _Result(None)
            return _Result({"state": self.job[0], "admin_priority": self.job[1]})
        if "FROM job_requester" in sql:
            # Evalúa la lista `IN (...)` del propio SQL: si se estrecha, la prueba lo nota.
            counted = {state for state in ("active", "paused", "cancelled") if f"'{state}'" in sql}
            return _Result(any(state in counted for state in self.requesters))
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

    monkeypatch.setattr(job_priority, "load_audit_actor", load_actor)
    monkeypatch.setattr(job_priority, "record", record)
    monkeypatch.setattr(job_priority, "AuditEntry", lambda **fields: fields)
    return entries


def _service(
    job: tuple[str, int | None] | None,
    *,
    requesters: tuple[str, ...] = ("active",),
    actor_row: dict | str | None = None,
    store: _Store | None = None,
) -> tuple[JobPriority, _Connection]:
    connection = _Connection(job, requesters, actor_row)
    return JobPriority(_Engine(connection), store or _Store()), connection  # type: ignore[arg-type]


async def _set(service: JobPriority) -> JobPriorityResult:
    return await service.set(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID, job_id=JOB_ID)


async def _clear(service: JobPriority) -> JobPriorityResult:
    return await service.clear(actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID, job_id=JOB_ID)


async def test_set_runs_the_statements_in_order_and_commits(audited: list) -> None:
    service, connection = _service(("queued", None))

    result = await _set(service)

    assert result == JobPriorityResult(job_id=JOB_ID, prioritised=True)
    order = [
        next(i for i, sql in enumerate(connection.statements) if marker(sql))
        for marker in (
            lambda sql: "lock_timeout" in sql,
            lambda sql: "FROM app_user" in sql,
            lambda sql: "FROM acquisition_job" in sql and sql.startswith("SELECT"),
            lambda sql: "FROM job_requester" in sql,
            lambda sql: sql.startswith("UPDATE"),
        )
    ]
    assert order == sorted(order) and len(set(order)) == 5
    assert "FOR UPDATE" in connection.statements[order[1]]
    assert "FOR UPDATE" in connection.statements[order[2]]
    assert len(audited) == 1
    assert connection.outcome == "commit"


@pytest.mark.parametrize("state", ["requested", "resolving", "queued"])
async def test_set_works_on_a_job_that_has_not_started(audited: list, state: str) -> None:
    service, connection = _service((state, None))

    result = await _set(service)

    assert result.prioritised is True
    assert connection.update_params == [{"job_id": JOB_ID}]
    assert "admin_priority = 1" in connection.updates[0]


async def test_a_missing_job_is_not_found_and_writes_nothing(audited: list) -> None:
    service, connection = _service(None)

    with pytest.raises(JobNotFoundError):
        await _set(service)

    assert connection.updates == [] and audited == []
    assert connection.outcome == "rollback"


async def test_a_job_without_a_live_requester_is_not_found_for_set_and_clear(audited: list) -> None:
    for operation in (_set, _clear):
        service, connection = _service(("queued", 1), requesters=("cancelled",))

        with pytest.raises(JobNotFoundError):
            await operation(service)

        assert connection.updates == [] and audited == []


async def test_a_job_whose_only_requesters_are_paused_is_not_not_found(audited: list) -> None:
    # Contar sólo 'active' filtraría la pausa privada de un usuario (D-345 Q5).
    service, connection = _service(("queued", None), requesters=("paused",))

    result = await _set(service)

    assert result.prioritised is True
    assert len(connection.updates) == 1


async def test_set_on_a_job_already_downloading_is_not_queued_and_does_not_update(audited: list) -> None:
    service, connection = _service(("downloading", None))

    with pytest.raises(JobNotQueuedError):
        await _set(service)

    assert connection.updates == [] and audited == []
    assert connection.outcome == "rollback"


async def test_clear_works_on_a_job_that_is_downloading(audited: list) -> None:
    service, connection = _service(("downloading", 1))

    result = await _clear(service)

    assert result == JobPriorityResult(job_id=JOB_ID, prioritised=False)
    assert "admin_priority = NULL" in connection.updates[0]
    assert len(audited) == 1
    assert audited[0]["action"] is AuditAction.DOWNLOADS_JOB_PRIORITY_REMOVED


async def test_set_when_already_prioritised_is_idempotent(audited: list) -> None:
    service, connection = _service(("queued", 1))

    result = await _set(service)

    assert result.prioritised is True
    assert connection.updates == [] and audited == []
    assert connection.outcome == "commit"


async def test_clear_removes_any_non_null_priority_not_only_one(audited: list) -> None:
    # La reclamación ordena por `admin_priority DESC`: un 5 heredado también es «priorizado».
    service, connection = _service(("queued", 5))

    result = await _clear(service)

    assert result.prioritised is False
    assert "admin_priority = NULL" in connection.updates[0]
    assert len(audited) == 1


async def test_set_over_another_non_null_priority_is_idempotent(audited: list) -> None:
    service, connection = _service(("queued", 5))

    result = await _set(service)

    assert result.prioritised is True
    assert connection.updates == [] and audited == []


async def test_clear_when_not_prioritised_is_idempotent(audited: list) -> None:
    service, connection = _service(("queued", None))

    result = await _clear(service)

    assert result.prioritised is False
    assert connection.updates == [] and audited == []
    assert connection.outcome == "commit"


async def test_the_audit_entry_names_the_job_with_an_empty_summary_and_no_target_user(audited: list) -> None:
    service, _ = _service(("queued", None))

    await _set(service)

    entry = audited[0]
    assert entry["action"] is AuditAction.DOWNLOADS_JOB_PRIORITISED
    assert entry["actor"] == f"actor:{ACTOR_ID}"
    assert entry["resource"].type is AuditResourceType.ACQUISITION_JOB
    assert entry["resource"].id == JOB_ID
    assert entry["change_summary"].as_json() == {}
    assert "target_user" not in entry


def test_the_updates_write_only_the_admin_priority_column() -> None:
    set_sql = str(job_priority._SET_SQL)
    clear_sql = str(job_priority._CLEAR_SQL)

    assert set_sql == "UPDATE acquisition_job SET admin_priority = 1 WHERE id = :job_id"
    assert clear_sql == "UPDATE acquisition_job SET admin_priority = NULL WHERE id = :job_id"
    assert "5s" in str(job_priority._SET_LOCK_TIMEOUT)


@pytest.mark.parametrize(
    ("actor_row", "permissions"),
    [
        ("missing", None),
        ({"role": "admin", "status": "disabled"}, None),
        (None, frozenset()),
    ],
    ids=["actor-deleted", "actor-disabled", "lost-queue-manage"],
)
async def test_an_actor_who_lost_access_changes_and_audits_nothing(
    audited: list, actor_row: dict | str | None, permissions: object
) -> None:
    service, connection = _service(("queued", None), actor_row=actor_row, store=_Store(permissions))  # type: ignore[arg-type]

    with pytest.raises(JobPriorityDeniedError):
        await _set(service)

    assert connection.updates == [] and audited == []
    assert not any("FROM acquisition_job" in sql for sql in connection.statements)


async def test_an_audit_failure_is_unavailable_and_the_transaction_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def load_actor(connection: object, *, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
        return "actor"

    async def failing_record(connection: object, entry: object) -> None:
        raise OperationalError("INSERT audit_event", {}, Exception("boom"))

    monkeypatch.setattr(job_priority, "load_audit_actor", load_actor)
    monkeypatch.setattr(job_priority, "record", failing_record)
    monkeypatch.setattr(job_priority, "AuditEntry", lambda **fields: fields)
    service, connection = _service(("queued", None))

    with pytest.raises(DatabaseUnavailableError):
        await _set(service)

    assert connection.outcome == "rollback"


async def test_a_lock_timeout_on_the_job_row_is_unavailable() -> None:
    class _LockTimeout(_Connection):
        async def execute(self, statement: object, params: dict | None = None) -> _Result:
            if str(statement).startswith("SELECT state, admin_priority"):
                raise OperationalError("SELECT ... FOR UPDATE", {}, Exception("55P03"))
            return await super().execute(statement, params)

    connection = _LockTimeout(("queued", None))

    with pytest.raises(DatabaseUnavailableError):
        await JobPriority(_Engine(connection), _Store()).clear(  # type: ignore[arg-type]
            actor_user_id=ACTOR_ID, actor_session_id=SESSION_ID, job_id=JOB_ID
        )

    assert connection.outcome == "rollback"
