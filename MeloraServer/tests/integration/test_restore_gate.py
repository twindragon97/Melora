"""Compuerta de restauración contra `melora_ci`: el estado de hoy la deja abierta.

Las escrituras se hacen como `melora_owner` en una transacción que se deshace.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.restore_gate import RestoreGateStatus, RestoreSignal, evaluate_restore_gate
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.keyring import Keyring

pytestmark = pytest.mark.asyncio

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(32)})


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


async def test_con_el_estado_de_hoy_la_compuerta_esta_abierta(test_db_env: Settings, tmp_path: Path):
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            state = (await connection.execute(text("SELECT state FROM restore_reconciliation"))).scalar_one()
            assert state == "idle"
            result = await evaluate_restore_gate(connection, instance_directory=tmp_path, keyring=_KEYRING)
            await connection.rollback()
    finally:
        await engine.dispose()
    assert result.status is RestoreGateStatus.OPEN
    assert result.signals == ()


async def test_con_failed_la_reconciliacion_esta_pendiente(test_db_env: Settings, tmp_path: Path):
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.execute(
                text(
                    "UPDATE restore_reconciliation SET state = 'failed', "
                    "failed_step = 1, error_code = 'test_failure' WHERE id = 1"
                )
            )
            result = await evaluate_restore_gate(connection, instance_directory=tmp_path, keyring=_KEYRING)
            await connection.rollback()
    finally:
        await engine.dispose()
    assert result.status is RestoreGateStatus.RECONCILIATION_PENDING
    assert RestoreSignal.S3_RECONCILIATION_UNFINISHED in result.signals
