"""Los candidatos diferidos del drenador excluyen a los usuarios en pausa (M15 S7a3)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from melora.acquisition import bulk_store


class _CapturingConnection:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> list[Any]:
        self.statements.append(str(statement))
        return []


async def test_los_dos_selectores_de_diferidos_excluyen_usuarios_en_pausa() -> None:
    connection = _CapturingConnection()
    now = datetime(2026, 1, 1, tzinfo=UTC)

    await bulk_store.list_due_deferred_items(connection, now=now, per_user_limit=5)  # type: ignore[arg-type]
    await bulk_store.list_due_provider_items(connection, now=now, per_user_limit=5)  # type: ignore[arg-type]

    assert len(connection.statements) == 2
    for sql in connection.statements:
        assert "user_scheduler_state" in sql
        assert "paused_at IS NOT NULL" in sql
        assert "scheduler.user_id = bulk.user_id" in sql
