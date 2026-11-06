"""Migración 0054 (M23c R-sR1): la API gana `UPDATE (is_filling)` sobre `mix`, y ninguna otra columna.

Compara el conjunto completo de columnas con `UPDATE` antes y después, porque `has_column_privilege` también es
verdadero por un permiso de tabla. Deja la base en `head`.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migration_0049 import _usable_columns
from tests.integration.test_migrations import _alembic_version

PREVIOUS = "0053_radio_album_entry"


async def _api_mix_update_columns(settings: Settings) -> set[str]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await _usable_columns(connection, settings.db_app.user, "mix", "UPDATE")
    finally:
        await engine.dispose()


async def test_0054_downgrade_quita_is_filling_y_upgrade_solo_anade_esa_columna(test_db_env: Settings) -> None:
    await apply_migrations()
    try:
        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        before = await _api_mix_update_columns(test_db_env)
        assert "is_filling" not in before

        await apply_migrations()
        after = await _api_mix_update_columns(test_db_env)
        assert after == before | {"is_filling"}
    finally:
        await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
