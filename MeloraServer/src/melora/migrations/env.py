"""Entorno de Alembic: asíncrono, con advisory lock de migraciones.

Construye su propio motor a partir de `melora.platform.config.Settings`
(rol `melora_owner`) e **ignora deliberadamente** `sqlalchemy.url` de
`alembic.ini`: ningún secreto vive en el repositorio
(`.claude/rules/security.md`). Toma el advisory lock de la clave 1
(`docs/specifications/advisory-lock-keys.md`) dentro de la misma
transacción que aplica las migraciones, y concede a `melora_app` y
`melora_worker` la lectura de `alembic_version` antes de hacer commit
(ADR-0004 §7, ADR-0010 §3.3.1).
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import context

from melora.data.advisory_lock import acquire_migrations_lock
from melora.data.migrate import grant_alembic_version_read
from melora.platform.config import load_settings

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None


def run_migrations_offline() -> None:
    raise RuntimeError(
        "Melora no soporta el modo offline de Alembic (--sql): las "
        "migraciones siempre se aplican contra una base de datos real, "
        "bajo el advisory lock de la clave 1."
    )


def _do_run_migrations(sync_connection: Connection) -> None:
    context.configure(connection=sync_connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    settings = load_settings()
    engine = create_async_engine(
        settings.owner_database_url, poolclass=pool.NullPool, hide_parameters=True
    )
    try:
        connection: AsyncConnection
        async with engine.connect() as connection:
            async with connection.begin():
                await acquire_migrations_lock(connection, settings.migration_lock_timeout_ms)
                await connection.run_sync(_do_run_migrations)
                await grant_alembic_version_read(connection, settings)
    finally:
        await engine.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
