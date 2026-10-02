"""`worker.main.run` purga la auditoría de verdad, con el rol y el motor reales.

Las pruebas unitarias del bucle usan una purga falsa; esta comprueba el cableado
que ellas no ven: que `run` construye el motor de `melora_worker`, que ese rol
puede ejecutar la función `SECURITY DEFINER`, y que el motor se cierra al
apagarse.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.worker import main as worker_main

_EXPIRED_AGE_DAYS = 800
_RETENTION_DAYS = 730
_PURGED_ACTION = "audit.retention.purged"
_TIMEOUT_SECONDS = 10


async def _owner_query(settings: Settings, sql: str, params: dict | None = None) -> list[dict]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                result = await connection.execute(text(sql), params or {})
                return [dict(row) for row in result.mappings()] if result.returns_rows else []
    finally:
        await engine.dispose()


async def test_run_purges_expired_entries_and_stops_promptly(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await apply_migrations()
    await _owner_query(test_db_env, "TRUNCATE audit_event")
    await _owner_query(
        test_db_env,
        "INSERT INTO audit_event (id, occurred_at, action, outcome, actor_kind, "
        "change_summary, retention_days_at_insert) "
        "VALUES (:id, :occurred_at, 'auth.session.revoked', 'succeeded', 'system', "
        "CAST('{}' AS jsonb), :retention_days)",
        {
            "id": uuid.uuid4(),
            "occurred_at": datetime.now(timezone.utc) - timedelta(days=_EXPIRED_AGE_DAYS),
            "retention_days": _RETENTION_DAYS,
        },
    )

    # `run` registra manejadores de señal reales; en una prueba se sustituyen
    # por una captura del evento para no pisar los del propio pytest.
    captured: dict[str, asyncio.Event] = {}
    monkeypatch.setattr(
        worker_main,
        "_register_shutdown_handlers",
        lambda _loop, stop_event: captured.update(stop_event=stop_event),
    )

    settings = dataclasses.replace(test_db_env, worker_heartbeat_interval_seconds=0.05)
    worker_task = asyncio.create_task(worker_main.run(settings))
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS):
            while True:
                purged = await _owner_query(
                    test_db_env,
                    "SELECT 1 FROM audit_event WHERE action = :action",
                    {"action": _PURGED_ACTION},
                )
                if purged:
                    break
                assert not worker_task.done(), "el worker terminó antes de purgar"
                await asyncio.sleep(0.05)
    finally:
        if "stop_event" in captured:
            captured["stop_event"].set()
        await asyncio.wait_for(worker_task, timeout=_TIMEOUT_SECONDS)

    remaining = await _owner_query(test_db_env, "SELECT action FROM audit_event")
    actions = [row["action"] for row in remaining]
    assert _PURGED_ACTION in actions
    assert "auth.session.revoked" not in actions
    await _owner_query(test_db_env, "TRUNCATE audit_event")
