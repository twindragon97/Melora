"""Migración 0076: lo que `melora_backup` puede leer (y lo que no puede escribir).

Todo son consultas de catálogo ejecutadas como `melora_owner`: no hace falta la
contraseña de `melora_backup`. Las tablas y secuencias se cuentan desde
`pg_class`, no desde una lista escrita a mano, para que la prueba siga
diciendo lo que dice cuando llegue la tabla siguiente.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

_BACKUP_ROLE = "melora_backup"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


async def _owner_rows(settings: Settings, sql: str, params: dict | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(sql), params or {})
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()


async def _owner_scalar(settings: Settings, sql: str, params: dict | None = None):
    rows = await _owner_rows(settings, sql, params)
    return next(iter(rows[0].values()))


async def test_no_public_table_or_sequence_lacks_select(test_db_env: Settings):
    rows = await _owner_rows(
        test_db_env,
        "SELECT c.relname::text AS name, c.relkind::text AS kind "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S') "
        "AND NOT has_table_privilege(:role, c.oid, 'SELECT') ORDER BY 1",
        {"role": _BACKUP_ROLE},
    )
    assert rows == [], f"{_BACKUP_ROLE} no puede leer: {[r['name'] for r in rows]}"

    total = await _owner_scalar(
        test_db_env,
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S')",
    )
    assert total > 0, "la consulta no vio ninguna tabla: la prueba sería vacua"


async def test_backup_role_can_use_schema_public(test_db_env: Settings):
    assert await _owner_scalar(
        test_db_env,
        "SELECT has_schema_privilege(:role, 'public', 'USAGE')",
        {"role": _BACKUP_ROLE},
    )


@pytest.mark.parametrize(
    ("table", "privilege"),
    [
        ("app_user", "INSERT"),
        ("app_user", "UPDATE"),
        ("app_user", "DELETE"),
        ("security_journal_entry", "INSERT"),
        ("security_journal_entry", "UPDATE"),
        ("security_journal_entry", "DELETE"),
    ],
)
async def test_backup_role_cannot_write(test_db_env: Settings, table: str, privilege: str):
    assert not await _owner_scalar(
        test_db_env,
        "SELECT has_table_privilege(:role, :table, :privilege)",
        {"role": _BACKUP_ROLE, "table": f"public.{table}", "privilege": privilege},
    )


async def test_backup_role_is_not_member_of_pg_read_all_data(test_db_env: Settings):
    # Esa pertenencia se retiró porque alcanza `pg_authid.rolpassword`.
    assert not await _owner_scalar(
        test_db_env,
        "SELECT pg_has_role(:role, 'pg_read_all_data', 'member')",
        {"role": _BACKUP_ROLE},
    )


async def test_default_privileges_reach_future_table_and_sequence(test_db_env: Settings):
    suffix = uuid.uuid4().hex[:8]
    table = f"zz_backup_grants_{suffix}"
    sequence = f"zz_backup_grants_seq_{suffix}"
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        try:
            async with engine.begin() as connection:
                await connection.execute(text(f"CREATE TABLE public.{table} (id integer)"))
                await connection.execute(text(f"CREATE SEQUENCE public.{sequence}"))
            async with engine.connect() as connection:
                result = await connection.execute(
                    text(
                        "SELECT "
                        "has_table_privilege(:role, :t, 'SELECT') AS table_select, "
                        "has_table_privilege(:role, :t, 'INSERT') AS table_insert, "
                        "has_sequence_privilege(:role, :s, 'SELECT') AS seq_select, "
                        "has_sequence_privilege(:role, :s, 'UPDATE') AS seq_update"
                    ),
                    {"role": _BACKUP_ROLE, "t": f"public.{table}", "s": f"public.{sequence}"},
                )
                row = result.mappings().one()
        finally:
            async with engine.begin() as connection:
                await connection.execute(text(f"DROP TABLE IF EXISTS public.{table}"))
                await connection.execute(text(f"DROP SEQUENCE IF EXISTS public.{sequence}"))
    finally:
        await engine.dispose()

    assert row["table_select"] is True
    assert row["table_insert"] is False
    assert row["seq_select"] is True
    assert row["seq_update"] is False
