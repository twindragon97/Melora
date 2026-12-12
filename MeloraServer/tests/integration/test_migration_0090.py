"""Migración 0090: las siete tablas del grafo pasan de `lastfm_*` a `graph_*`, con todas sus restricciones.

Las pruebas bajan como mucho a `0089_graph_provider` y dejan la base en `head`, con o sin fallo. Las filas de prueba
llevan una clave con prefijo propio y se borran al terminar.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migration_0089 import (
    GRAPH_TABLES,
    GRAPH_TABLES_BEFORE_RENAME,
    _grants,
)
from tests.integration.test_migrations import _alembic_version

PREVIOUS = "0089_graph_provider"
KEY = "m0090-artist"
PROVIDERS = ("lastfm", "listenbrainz")


def _engine(settings: Settings):
    return create_async_engine(settings.owner_database_url, poolclass=NullPool)


async def _snapshot(connection, tables: tuple[str, ...]) -> list[tuple[str, str, str]]:
    rows = await connection.execute(
        text(
            "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid::regclass::text = ANY(:tables) ORDER BY 1, 2"
        ),
        {"tables": list(tables)},
    )
    return [tuple(row) for row in rows]


async def _existing_tables(connection, tables: tuple[str, ...]) -> set[str]:
    rows = await connection.execute(
        text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename = ANY(:tables)"),
        {"tables": list(tables)},
    )
    return {row[0] for row in rows}


async def _insert_rows(connection) -> None:
    for provider in PROVIDERS:
        await connection.execute(
            text(
                "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version) "
                "VALUES (:p, :k, 'X', 1)"
            ),
            {"p": provider, "k": KEY},
        )
        await connection.execute(
            text(
                "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
                "VALUES (:p, :k, 'otro', 'Otro', 0.5)"
            ),
            {"p": provider, "k": KEY},
        )


async def _count_by_provider(connection, table: str) -> dict[str, int]:
    rows = await connection.execute(
        text(f"SELECT provider, count(*) FROM {table} WHERE artist_key = :k GROUP BY provider"), {"k": KEY}
    )
    return {provider: count for provider, count in rows}


async def test_0090_en_la_cabeza_ninguna_restriccion_conserva_lastfm_ni_quedan_tablas_viejas(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        async with engine.connect() as connection:
            assert await _existing_tables(connection, GRAPH_TABLES) == set(GRAPH_TABLES)
            assert await _existing_tables(connection, GRAPH_TABLES_BEFORE_RENAME) == set()
            snapshot = await _snapshot(connection, GRAPH_TABLES)
            assert {table for table, _, _ in snapshot} == set(GRAPH_TABLES)
            assert [name for _, name, _ in snapshot if "lastfm" in name] == []
    finally:
        await engine.dispose()


async def test_0090_downgrade_devuelve_los_nombres_viejos_y_reaplicar_deja_lo_mismo(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        async with engine.connect() as connection:
            before = await _snapshot(connection, GRAPH_TABLES)
        assert before
        try:
            await downgrade_to(PREVIOUS)
            assert await _alembic_version(test_db_env) == PREVIOUS
            async with engine.connect() as connection:
                assert await _existing_tables(connection, GRAPH_TABLES_BEFORE_RENAME) == set(
                    GRAPH_TABLES_BEFORE_RENAME
                )
                assert await _existing_tables(connection, GRAPH_TABLES) == set()
                down = await _snapshot(connection, GRAPH_TABLES_BEFORE_RENAME)
                assert {table for table, _, _ in down} == set(GRAPH_TABLES_BEFORE_RENAME)
                assert [name for _, name, _ in down if "graph_" in name] == []
                assert len(down) == len(before)
        finally:
            await apply_migrations()
        assert await _alembic_version(test_db_env) == code_head_revision()
        async with engine.connect() as connection:
            assert await _snapshot(connection, GRAPH_TABLES) == before
    finally:
        await engine.dispose()


async def test_0090_los_datos_sobreviven_al_renombrado_de_ida_y_vuelta(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        try:
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM graph_artist WHERE artist_key = :k"), {"k": KEY})
                await _insert_rows(connection)
            expected = {"lastfm": 1, "listenbrainz": 1}

            await downgrade_to(PREVIOUS)
            async with engine.connect() as connection:
                assert await _count_by_provider(connection, "lastfm_artist_cache") == expected
                assert await _count_by_provider(connection, "lastfm_similar_artist") == expected

            await apply_migrations()
            async with engine.connect() as connection:
                assert await _count_by_provider(connection, "graph_artist") == expected
                assert await _count_by_provider(connection, "graph_similar_artist") == expected
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM graph_artist WHERE artist_key = :k"), {"k": KEY})
        assert await _alembic_version(test_db_env) == code_head_revision()
    finally:
        await engine.dispose()


async def test_0090_los_permisos_de_la_app_son_los_mismos_tras_el_ida_y_vuelta(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        async with engine.connect() as connection:
            before = await _grants(connection, test_db_env.db_app.user)
        assert before["graph_track_duration"]["SELECT"]
        try:
            await downgrade_to(PREVIOUS)
        finally:
            await apply_migrations()
        async with engine.connect() as connection:
            assert await _grants(connection, test_db_env.db_app.user) == before
    finally:
        await engine.dispose()
