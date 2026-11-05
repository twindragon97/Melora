"""Migración 0053 (M23c S11d): el worker lee las posiciones de `album_track`, y nada más de esa tabla.

`has_column_privilege` devuelve verdadero también por un permiso de tabla, así que comparar el conjunto completo
de columnas con lo esperado es lo que detecta un `GRANT` de tabla sobrante. Deja la base en `head`.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migration_0049 import _usable_columns
from tests.integration.test_migrations import _alembic_version

PREVIOUS = "0052_radio_demand_read"
_WORKER_ALBUM_TRACK_SELECT = {"album_id", "track_id", "disc_no", "track_no"}


async def test_0053_el_worker_lee_solo_las_posiciones_de_album_track(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            worker = test_db_env.db_worker.user
            assert await _usable_columns(connection, worker, "album_track", "SELECT") == _WORKER_ALBUM_TRACK_SELECT
            for privilege in ("INSERT", "UPDATE"):
                assert await _usable_columns(connection, worker, "album_track", privilege) == set(), privilege
    finally:
        await engine.dispose()


async def test_0053_downgrade_revoca_y_se_reaplica(test_db_env: Settings) -> None:
    await apply_migrations()
    try:
        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
        try:
            async with engine.connect() as connection:
                assert await _usable_columns(connection, test_db_env.db_worker.user, "album_track", "SELECT") == set()
        finally:
            await engine.dispose()
    finally:
        await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
