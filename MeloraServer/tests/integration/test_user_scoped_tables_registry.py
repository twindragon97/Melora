"""ADR-0004 §7: toda columna `user_id` real está en `USER_SCOPED_TABLES`.

Contra un esquema real, no contra el registro leyéndose a sí mismo: una tabla
con `user_id` que no esté declarada debe hacer fallar la build (D-86).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.data.user_scoped_tables import USER_SCOPED_TABLES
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

    assert tables_with_user_id == set(USER_SCOPED_TABLES)


def test_app_user_no_esta_en_el_registro() -> None:
    # `app_user` es la tabla de identidad, no una tabla *de* un usuario: no
    # tiene columna `user_id` y no debe declararse (M3 §5.3).
    assert "app_user" not in USER_SCOPED_TABLES
