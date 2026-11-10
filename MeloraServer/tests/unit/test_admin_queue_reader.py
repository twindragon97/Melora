"""`AdminQueueReader.read` lee todo en una sola transacción consistente (M24c-1a R1, M2)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from melora.acquisition.admin_queue import AdminQueueReader

_NOW = datetime(2026, 11, 9, tzinfo=UTC)

_STATS_ROW = {"downloading": 1, "queued": 2, "failed": 3, "retryable_failed": 1}
_SCHEDULER_ROW = {
    "max_parallel_jobs": 2,
    "admin_paused_at": None,
    "admin_paused_by": None,
    "display_name": None,
    "actor_exists": False,
    "brake_level": 0,
    "brake_until": None,
    "brake_reason": None,
    "brake_forgotten": False,
    "generated_at": _NOW,
}


class _Result:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def mappings(self) -> _Result:
        return self

    def one(self) -> dict[str, object]:
        return self._rows[0]

    def all(self) -> list[dict[str, object]]:
        return self._rows


class _Connection:
    def __init__(self, transaction_id: int, log: list[tuple[int, str]]) -> None:
        self._transaction_id = transaction_id
        self._log = log

    async def execute(self, statement: object) -> _Result:
        sql = str(statement)
        self._log.append((self._transaction_id, sql))
        if "acquisition_scheduler" in sql:
            return _Result([_SCHEDULER_ROW])
        if "FROM job_requester jr" in sql:
            return _Result([])
        if "per_job" in sql:
            return _Result([_STATS_ROW])
        return _Result([])


class _Transaction:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    async def __aenter__(self) -> _Connection:
        return self._connection

    async def __aexit__(self, *exc_info: object) -> None:
        return None


class _RecordingEngine:
    def __init__(self) -> None:
        self.log: list[tuple[int, str]] = []
        self.begins = 0

    def begin(self) -> _Transaction:
        self.begins += 1
        return _Transaction(_Connection(self.begins, self.log))


@pytest.mark.asyncio
async def test_read_runs_everything_in_one_repeatable_read_transaction() -> None:
    engine = _RecordingEngine()

    await AdminQueueReader(engine).read()  # type: ignore[arg-type]

    assert engine.begins == 1
    assert len(engine.log) == 4
    assert engine.log[0][1] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
    assert "per_job" in engine.log[1][1]
    assert "FROM job_requester jr" in engine.log[2][1]
    assert "acquisition_scheduler" in engine.log[3][1]
    assert {transaction_id for transaction_id, _ in engine.log} == {1}
