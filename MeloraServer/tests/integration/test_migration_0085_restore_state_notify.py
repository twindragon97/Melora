"""Migracion 0085 (M25 P4): `restore_reconciliation.state` emite `NOTIFY restore_reconciliation_state` con el estado.

El `LISTEN` es real, en una conexion asyncpg aparte (como la prueba de la 0066). La carga es solo el estado nuevo: sin
datos personales. Deja la base en `head` y la fila en `idle` al terminar.
"""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migrations import _alembic_version
from tests.integration.test_scheduler_claim import _owner_run

PREVIOUS = "0084_worker_gate_grants"
_CHANNEL = "restore_reconciliation_state"
_TRIGGER = "restore_reconciliation_notify_state"
_SETTLE_SECONDS = 0.5
_RESET_SQL = (
    "UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, lease_expires_at = NULL, "
    "heartbeat_at = NULL, failed_step = NULL, error_code = NULL WHERE id = 1"
)
_TO_RUNNING_SQL = (
    "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'replica-a', "
    "lease_expires_at = now() + interval '1 minute' WHERE id = 1"
)
_TO_FAILED_SQL = (
    "UPDATE restore_reconciliation SET state = 'failed', claimed_by = NULL, lease_expires_at = NULL, "
    "failed_step = 3, error_code = 'step_failed' WHERE id = 1"
)


async def _notices_while(settings: Settings, statement: str) -> list[str]:
    received: list[str] = []
    credentials = settings.db_app
    connection = await asyncpg.connect(
        user=credentials.user,
        password=credentials.password,
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
        timeout=10,
    )

    def on_message(_connection: Any, _pid: int, _channel: str, payload: str) -> None:
        received.append(payload)

    await connection.add_listener(_CHANNEL, on_message)
    try:
        await _owner_run(settings, statement)
        await asyncio.sleep(_SETTLE_SECONDS)
    finally:
        await connection.close()
    return received


async def _trigger_count(settings: Settings) -> int:
    rows = await _owner_run(settings, "SELECT count(*) FROM pg_trigger WHERE tgname = :n", {"n": _TRIGGER})
    return rows[0][0]


async def test_0085_cada_cambio_de_estado_emite_el_estado_nuevo_y_nada_mas(test_db_env: Settings) -> None:
    await apply_migrations()
    try:
        await _owner_run(test_db_env, _RESET_SQL)
        assert await _notices_while(test_db_env, "UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1") == [
            "pending"
        ]
        assert await _notices_while(test_db_env, _TO_RUNNING_SQL) == ["running"]
        assert await _notices_while(test_db_env, _TO_FAILED_SQL) == ["failed"]
        assert await _notices_while(test_db_env, _RESET_SQL) == ["idle"]
    finally:
        await _owner_run(test_db_env, _RESET_SQL)


async def test_0085_un_update_que_no_cambia_el_estado_no_emite(test_db_env: Settings) -> None:
    await apply_migrations()
    await _owner_run(test_db_env, _RESET_SQL)
    assert await _notices_while(test_db_env, "UPDATE restore_reconciliation SET state = state WHERE id = 1") == []
    assert (
        await _notices_while(
            test_db_env, "UPDATE restore_reconciliation SET last_reconciled_at = now() WHERE id = 1"
        )
        == []
    )
    await _owner_run(test_db_env, "UPDATE restore_reconciliation SET last_reconciled_at = NULL WHERE id = 1")


async def test_0085_downgrade_quita_el_disparador_y_upgrade_lo_devuelve(test_db_env: Settings) -> None:
    await apply_migrations()
    try:
        assert await _trigger_count(test_db_env) == 1
        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        assert await _trigger_count(test_db_env) == 0
        functions = await _owner_run(
            test_db_env, "SELECT count(*) FROM pg_proc WHERE proname = 'restore_reconciliation_notify_state'"
        )
        assert functions[0][0] == 0
        assert await _notices_while(test_db_env, "UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1") == []
        await _owner_run(test_db_env, _RESET_SQL)

        await apply_migrations()
        assert await _trigger_count(test_db_env) == 1
        assert await _notices_while(test_db_env, "UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1") == [
            "pending"
        ]
    finally:
        await apply_migrations()
        await _owner_run(test_db_env, _RESET_SQL)
    assert await _alembic_version(test_db_env) == code_head_revision()
