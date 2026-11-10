"""`delete_user_in_transaction` marca como borrada la pausa de la cola que hizo la cuenta (M24c-2 S3b-3)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from melora.audit.entry import AuditActor
from melora.data.user_scoped_tables import USER_SCOPED_TABLES
from melora.identity import user_deletion
from melora.identity.permissions import Role

_USER_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")


class _FakeConnection:
    def __init__(self, events: list[tuple[str, dict[str, Any]]]) -> None:
        self._events = events

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        self._events.append((str(statement), params or {}))
        return SimpleNamespace(
            one=lambda: SimpleNamespace(result_pseudonym="p", result_actor_rows=0, result_target_rows=0)
        )


async def _run() -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []

    async def fake_record(connection: Any, entry: Any) -> None:
        events.append(("RECORD", {}))

    original = user_deletion.record
    user_deletion.record = fake_record  # type: ignore[assignment]
    try:
        await user_deletion.delete_user_in_transaction(
            _FakeConnection(events),  # type: ignore[arg-type]
            user_id=_USER_ID,
            display_name="Ana",
            role=Role.LISTENER,
            actor=AuditActor.system(),
        )
    finally:
        user_deletion.record = original  # type: ignore[assignment]
    return events


def _index_of_update(events: list[tuple[str, dict[str, Any]]]) -> int:
    return next(i for i, (sql, _) in enumerate(events) if sql.startswith("UPDATE acquisition_scheduler"))


@pytest.mark.asyncio
async def test_updates_scheduler_with_deleted_account_marker() -> None:
    events = await _run()

    sql, params = events[_index_of_update(events)]
    assert "admin_paused_by = :marker" in sql
    assert "WHERE admin_paused_by = :user_id" in sql
    assert params == {"user_id": _USER_ID, "marker": uuid.UUID(int=0)}


@pytest.mark.asyncio
async def test_update_runs_after_record_and_before_every_private_delete() -> None:
    events = await _run()

    update_index = _index_of_update(events)
    deletes = [i for i, (sql, _) in enumerate(events) if sql.startswith("DELETE FROM")]
    assert len(deletes) == len(USER_SCOPED_TABLES)
    assert events[0][0] == "RECORD"
    assert 0 < update_index < min(deletes)
