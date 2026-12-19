"""Migración 0093: `mix_generation_state.purge_epoch` y sus permisos.

Las pruebas bajan como mucho a `0092_graph_claim_lease` y dejan la base en `head`, con o sin fallo.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migrations import _alembic_version

PREVIOUS = "0092_graph_claim_lease"
TABLE = "mix_generation_state"
APP_COLUMN_PRIVILEGES = (
    ("purge_epoch", "SELECT"),
    ("purge_epoch", "UPDATE"),
    ("demand", "UPDATE"),
    ("not_before", "UPDATE"),
    ("cycle_turns", "UPDATE"),
)


def _owner(settings: Settings):
    return create_async_engine(settings.owner_database_url, poolclass=NullPool)


async def _purge_epoch_column(connection) -> tuple[str, str, str] | None:
    row = (
        await connection.execute(
            text(
                "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = 'purge_epoch'"
            ),
            {"t": TABLE},
        )
    ).first()
    return None if row is None else (row[0], row[1], row[2])


async def _has_privilege(connection, role: str, column: str, privilege: str) -> bool:
    return bool(
        await connection.scalar(
            text("SELECT has_column_privilege(:role, :table, :column, :privilege)"),
            {"role": role, "table": TABLE, "column": column, "privilege": privilege},
        )
    )


async def test_0093_reaplicar_no_falla_y_la_columna_tiene_default_check_y_permisos(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await apply_migrations()
    engine = _owner(test_db_env)
    try:
        async with engine.connect() as connection:
            assert await _purge_epoch_column(connection) == ("bigint", "NO", "0")
            check = await connection.scalar(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname = 'ck_mix_generation_state_purge_epoch'"
                )
            )
            assert check is not None and "purge_epoch >= 0" in check
            for column, privilege in APP_COLUMN_PRIVILEGES:
                assert await _has_privilege(connection, test_db_env.db_app.user, column, privilege), (
                    f"melora_app no tiene {privilege} sobre {TABLE}.{column}"
                )
            for privilege in ("SELECT", "UPDATE"):
                assert await _has_privilege(connection, test_db_env.db_worker.user, "purge_epoch", privilege)
    finally:
        await engine.dispose()


async def test_0093_downgrade_quita_la_columna_y_volver_a_subir_la_recrea(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _owner(test_db_env)
    try:
        try:
            await downgrade_to(PREVIOUS)
            assert await _alembic_version(test_db_env) == PREVIOUS
            async with engine.connect() as connection:
                assert await _purge_epoch_column(connection) is None
                assert not await _has_privilege(
                    connection, test_db_env.db_app.user, "cycle_turns", "UPDATE"
                )
        finally:
            await apply_migrations()
        assert await _alembic_version(test_db_env) == code_head_revision()
        async with engine.connect() as connection:
            assert await _purge_epoch_column(connection) is not None
    finally:
        await engine.dispose()
