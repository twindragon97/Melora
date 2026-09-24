"""`acquire_migrations_lock` falla con timeout en vez de colgarse para siempre.

Es la garantía de que dos procesos `api` migrando a la vez no se pisan
(ADR-0010 §3.3.1): el segundo debe recibir `MigrationLockTimeoutError`
rápido, no quedarse esperando indefinidamente el advisory lock que el
primero mantiene abierto. Integración real porque es PostgreSQL quien
decide cuándo vence `lock_timeout`, no algo que se pueda simular con un
doble.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.advisory_lock import (
    MIGRATIONS_LOCK_CLASSID,
    MIGRATIONS_LOCK_OBJID,
    acquire_migrations_lock,
)
from melora.platform.config import Settings
from melora.platform.errors import MigrationLockTimeoutError


async def test_acquire_migrations_lock_agota_el_tiempo_en_vez_de_colgarse(
    test_db_env: Settings,
) -> None:
    holder_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    waiter_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with holder_engine.connect() as holder_connection:
            async with holder_connection.begin():
                # Toma el lock y lo mantiene dentro de una transacción abierta,
                # sin hacer commit: es justo la situación de un `api` que
                # sigue migrando.
                await holder_connection.execute(
                    text("SELECT pg_advisory_xact_lock(:classid, :objid)"),
                    {"classid": MIGRATIONS_LOCK_CLASSID, "objid": MIGRATIONS_LOCK_OBJID},
                )

                async with waiter_engine.connect() as waiter_connection:
                    async with waiter_connection.begin():
                        with pytest.raises(MigrationLockTimeoutError):
                            await acquire_migrations_lock(waiter_connection, lock_timeout_ms=200)
    finally:
        await holder_engine.dispose()
        await waiter_engine.dispose()
