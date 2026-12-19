"""Migración 0092: columnas de arriendo del reclamo del grafo.

Las pruebas bajan como mucho a `0091_listenbrainz_state` y dejan la base en `head`, con o sin fallo.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migrations import _alembic_version

PREVIOUS = "0091_listenbrainz_state"
LEASE_COLUMNS = (
    ("graph_artist", "similar_claimed_until"),
    ("graph_artist", "tags_claimed_until"),
    ("graph_artist", "top_tracks_claimed_until"),
    ("graph_tag", "claimed_until"),
)


def _owner(settings: Settings):
    return create_async_engine(settings.owner_database_url, poolclass=NullPool)


async def _column_type(connection, table: str, column: str) -> tuple[str, str] | None:
    row = (
        await connection.execute(
            text(
                "SELECT data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        )
    ).first()
    return None if row is None else (row[0], row[1])


async def test_0092_reaplicar_no_falla_y_las_columnas_son_timestamptz_nulas_con_permiso_del_worker(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await apply_migrations()
    engine = _owner(test_db_env)
    try:
        async with engine.connect() as connection:
            for table, column in LEASE_COLUMNS:
                assert await _column_type(connection, table, column) == ("timestamp with time zone", "YES")
                for privilege in ("SELECT", "UPDATE"):
                    assert await connection.scalar(
                        text("SELECT has_column_privilege(:role, :table, :column, :privilege)"),
                        {
                            "role": test_db_env.db_worker.user,
                            "table": table,
                            "column": column,
                            "privilege": privilege,
                        },
                    ), f"el worker no tiene {privilege} sobre {table}.{column}"
    finally:
        await engine.dispose()


async def test_0092_downgrade_quita_las_columnas_y_volver_a_subir_las_recrea(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _owner(test_db_env)
    try:
        try:
            await downgrade_to(PREVIOUS)
            assert await _alembic_version(test_db_env) == PREVIOUS
            async with engine.connect() as connection:
                for table, column in LEASE_COLUMNS:
                    assert await _column_type(connection, table, column) is None
        finally:
            await apply_migrations()
        assert await _alembic_version(test_db_env) == code_head_revision()
        async with engine.connect() as connection:
            for table, column in LEASE_COLUMNS:
                assert await _column_type(connection, table, column) is not None
    finally:
        await engine.dispose()
