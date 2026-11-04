"""Migración 0049 (M22b S4f): `awaiting_duration_since` y permisos por columna de la resolución.

`has_column_privilege` devuelve verdadero también por un permiso de tabla, así que comparar el conjunto
completo de columnas con lo esperado es lo que detecta un `GRANT` de tabla sobrante.
Todas las pruebas dejan la base en `head` al terminar, con o sin fallo.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migrations import _alembic_version

PREVIOUS = "0048_lastfm_loved_sync"

_LOVED_ITEM_WORKER_SELECT = {
    "user_id", "artist_key", "title_key", "artist_name", "title", "normalizer_version",
    "resolution_class", "resolution_state", "first_seen_at", "awaiting_duration_since",
}
_DURATION_API_SELECT = {"artist_key", "title_key", "normalizer_version", "duration_s", "expires_at"}


async def _usable_columns(connection, role: str, table: str, privilege: str) -> set[str]:
    rows = await connection.execute(
        text(
            "SELECT c.column_name FROM information_schema.columns c "
            "WHERE c.table_schema = 'public' AND c.table_name = :t "
            "AND has_column_privilege(:r, 'public.' || c.table_name, c.column_name, :p)"
        ),
        {"t": table, "r": role, "p": privilege},
    )
    return set(rows.scalars().all())


async def _column_exists(connection, table: str, column: str) -> bool:
    return bool(
        (
            await connection.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
                ),
                {"t": table, "c": column},
            )
        ).scalar_one()
    )


async def test_0049_columna_y_permisos_del_worker_sobre_loved_item(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            assert await _column_exists(connection, "lastfm_loved_item", "awaiting_duration_since")
            worker = test_db_env.db_worker.user
            assert (
                await _usable_columns(connection, worker, "lastfm_loved_item", "SELECT")
                == _LOVED_ITEM_WORKER_SELECT
            )
            # Ninguna consulta del worker lee `not_before` (D-317): no se le concede.
            assert "not_before" not in await _usable_columns(
                connection, worker, "lastfm_loved_item", "SELECT"
            )
            for privilege in ("INSERT", "UPDATE"):
                assert (
                    await _usable_columns(connection, worker, "lastfm_loved_item", privilege)
                    == set()
                ), privilege
            assert not (
                await connection.execute(
                    text("SELECT has_table_privilege(:r, 'lastfm_loved_item', 'DELETE')"),
                    {"r": worker},
                )
            ).scalar_one()
    finally:
        await engine.dispose()


async def test_0049_permisos_de_la_api_sobre_la_cache_de_duraciones(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            app = test_db_env.db_app.user
            assert (
                await _usable_columns(connection, app, "lastfm_track_duration", "SELECT")
                == _DURATION_API_SELECT
            )
            for privilege in ("INSERT", "UPDATE"):
                assert (
                    await _usable_columns(connection, app, "lastfm_track_duration", privilege)
                    == set()
                ), privilege
    finally:
        await engine.dispose()


async def test_0049_downgrade_revoca_y_suelta_la_columna_y_se_reaplica(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    try:
        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
        try:
            async with engine.connect() as connection:
                assert not await _column_exists(
                    connection, "lastfm_loved_item", "awaiting_duration_since"
                )
                assert (
                    await _usable_columns(
                        connection, test_db_env.db_worker.user, "lastfm_loved_item", "SELECT"
                    )
                    == set()
                )
                assert (
                    await _usable_columns(
                        connection, test_db_env.db_app.user, "lastfm_track_duration", "SELECT"
                    )
                    == set()
                )
        finally:
            await engine.dispose()
    finally:
        await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
