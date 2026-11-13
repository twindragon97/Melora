"""ADR-0004 §7: toda columna `user_id` real está en `USER_SCOPED_TABLES`.

Contra un esquema real, no contra el registro leyéndose a sí mismo: una tabla
con `user_id` que no esté declarada debe hacer fallar la build (D-86).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.data.user_scoped_tables import CASCADE_DELETED_USER_TABLES, USER_SCOPED_TABLES
from melora.platform.config import Settings


async def test_toda_columna_user_id_del_esquema_esta_registrada(test_db_env: Settings) -> None:
    await apply_migrations()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND column_name = 'user_id'"
                )
            )
            tables_with_user_id = {row[0] for row in result}
    finally:
        await engine.dispose()

    assert tables_with_user_id == set(USER_SCOPED_TABLES) | set(CASCADE_DELETED_USER_TABLES)


def test_registro_y_exenciones_son_disjuntos() -> None:
    assert set(USER_SCOPED_TABLES).isdisjoint(CASCADE_DELETED_USER_TABLES)


async def test_cada_tabla_exenta_tiene_fk_en_cascada_desde_su_columna_hacia_app_user(
    test_db_env: Settings,
) -> None:
    await apply_migrations()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            for table, column in CASCADE_DELETED_USER_TABLES.items():
                cascading_foreign_keys = await connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_constraint c "
                        "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey) "
                        "WHERE c.contype = 'f' AND c.conrelid = CAST(:table AS regclass) "
                        "AND c.confrelid = 'public.app_user'::regclass "
                        "AND c.confdeltype = 'c' AND array_length(c.conkey, 1) = 1 "
                        "AND a.attname = :column"
                    ),
                    {"table": f"public.{table}", "column": column},
                )
                assert cascading_foreign_keys == 1, table
    finally:
        await engine.dispose()


def test_app_user_no_esta_en_el_registro() -> None:
    # `app_user` es la tabla de identidad, no una tabla *de* un usuario: no
    # tiene columna `user_id` y no debe declararse (M3 §5.3).
    assert "app_user" not in USER_SCOPED_TABLES
