"""Migraciones contra `melora_ci`: deben ser realmente idempotentes.

Aplicarlas dos veces debe dejar la misma revisión en `alembic_version` y
las mismas extensiones activas (ADR-0010 §3.3.7: "prohibido el patrón de
`ALTER TABLE` dentro de `try/except`"; la idempotencia real es lo que
sustituye a ese patrón).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings


async def _alembic_version(settings: Settings) -> str | None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            table_exists = await connection.scalar(
                text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
            )
            if not table_exists:
                return None
            return await connection.scalar(text("SELECT version_num FROM alembic_version"))
    finally:
        await engine.dispose()


async def _installed_extensions(settings: Settings) -> set[str]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT extname FROM pg_extension WHERE extname IN ('pg_trgm', 'unaccent')")
            )
            return {row[0] for row in result}
    finally:
        await engine.dispose()


async def test_applying_migrations_twice_is_idempotent(test_db_env: Settings) -> None:
    await apply_migrations()
    version_after_first_run = await _alembic_version(test_db_env)
    extensions_after_first_run = await _installed_extensions(test_db_env)

    await apply_migrations()
    version_after_second_run = await _alembic_version(test_db_env)
    extensions_after_second_run = await _installed_extensions(test_db_env)

    assert version_after_first_run == code_head_revision()
    assert version_after_first_run == version_after_second_run
    assert extensions_after_first_run == extensions_after_second_run == {"pg_trgm", "unaccent"}
