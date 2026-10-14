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

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings


async def _table_exists(settings: Settings, table_name: str) -> bool:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return bool(
                await connection.scalar(
                    text("SELECT to_regclass(:name) IS NOT NULL"), {"name": f"public.{table_name}"}
                )
            )
    finally:
        await engine.dispose()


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


async def test_downgrading_to_base_reverses_every_migration(test_db_env: Settings) -> None:
    """`downgrade()` de cada migración, ejecutado de verdad (revisión de código
    de M3, A7 punto 4): antes de esta prueba ningún `downgrade()` corría
    nunca -- ni siquiera el de `0001` -- así que un `downgrade()` roto no lo
    habría detectado nadie hasta el día de necesitarlo de verdad.

    Deja la base en `head` otra vez al terminar (con o sin fallo): las demás
    pruebas de integración de este módulo asumen el esquema migrado.
    """
    await apply_migrations()
    assert await _table_exists(test_db_env, "app_user") is True
    assert await _table_exists(test_db_env, "session") is True

    try:
        await downgrade_to("base")

        assert await _alembic_version(test_db_env) is None
        assert await _table_exists(test_db_env, "app_user") is False
        assert await _table_exists(test_db_env, "session") is False
        assert await _installed_extensions(test_db_env) == set()
    finally:
        await apply_migrations()

    assert await _alembic_version(test_db_env) == code_head_revision()
    assert await _table_exists(test_db_env, "app_user") is True
    assert await _installed_extensions(test_db_env) == {"pg_trgm", "unaccent"}


async def test_0019_recent_search_sube_y_baja_limpiamente(test_db_env: Settings) -> None:
    """`0019` crea `recent_search` y su downgrade la quita sin tocar `0018`."""
    await apply_migrations()
    assert await _table_exists(test_db_env, "recent_search") is True

    try:
        await downgrade_to("0018_local_search_unaccent")
        assert await _table_exists(test_db_env, "recent_search") is False
        assert await _alembic_version(test_db_env) == "0018_local_search_unaccent"
    finally:
        await apply_migrations()

    assert await _table_exists(test_db_env, "recent_search") is True
    assert await _alembic_version(test_db_env) == code_head_revision()
