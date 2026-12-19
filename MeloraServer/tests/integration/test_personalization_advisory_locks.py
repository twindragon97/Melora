"""Claves 16 y 17 contra PostgreSQL: restauración real del `lock_timeout` y compatibilidad compartida/exclusiva."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.advisory_lock import (
    acquire_personalization_instance_gate,
    acquire_personalization_user_lock,
)
from melora.platform.config import Settings
from melora.platform.errors import PersonalizationLockTimeoutError


async def _show_timeout(connection) -> str:
    return (await connection.execute(text("SHOW lock_timeout"))).scalar_one()


async def test_las_dos_claves_dejan_el_lock_timeout_como_estaba(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SET LOCAL lock_timeout = '7s'"))
            await acquire_personalization_instance_gate(connection, exclusive=False)
            assert await _show_timeout(connection) == "7s"
            await acquire_personalization_user_lock(connection, uuid.uuid4())
            assert await _show_timeout(connection) == "7s"
            await connection.rollback()
    finally:
        await engine.dispose()


async def test_la_puerta_compartida_convive_y_la_exclusiva_espera_hasta_vencer(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as first, engine.connect() as second:
            await acquire_personalization_instance_gate(first, exclusive=False)
            await acquire_personalization_instance_gate(second, exclusive=False)
            await second.rollback()
            with pytest.raises(PersonalizationLockTimeoutError):
                await acquire_personalization_instance_gate(second, exclusive=True)
            await second.rollback()
            await first.rollback()
    finally:
        await engine.dispose()
