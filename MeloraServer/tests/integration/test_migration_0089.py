"""Migración 0089: columna `provider` y claves compuestas en las tablas del grafo.

Las filas de prueba llevan una clave con prefijo propio y se borran al terminar. Ninguna prueba baja de 0088 y todas
dejan la base en `head`, con o sin fallo.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migrations import _alembic_version
from tests.integration.test_migration_0049 import _usable_columns

PREVIOUS = "0088_lastfm_pro_required"
KEY = "m0089-artist"
TAG = "m0089-tag"
GRAPH_TABLES = (
    "lastfm_artist_cache",
    "lastfm_similar_artist",
    "lastfm_artist_tag",
    "lastfm_artist_top_track",
    "lastfm_tag_cache",
    "lastfm_tag_top_track",
    "lastfm_track_duration",
)
NEW_DURATION_SOURCES = ("top_recordings", "recording_metadata", "musicbrainz_recording")


async def _purge(connection) -> None:
    await connection.execute(text("DELETE FROM lastfm_artist_cache WHERE artist_key = :k"), {"k": KEY})
    await connection.execute(text("DELETE FROM lastfm_tag_cache WHERE tag_key = :k"), {"k": TAG})
    await connection.execute(text("DELETE FROM lastfm_track_duration WHERE artist_key = :k"), {"k": KEY})


async def _insert_artist(connection, provider: str) -> None:
    await connection.execute(
        text(
            "INSERT INTO lastfm_artist_cache (provider, artist_key, artist_name, normalizer_version) "
            "VALUES (:p, :k, 'X', 1)"
        ),
        {"p": provider, "k": KEY},
    )


async def _insert_similar(connection, provider: str) -> None:
    await connection.execute(
        text(
            "INSERT INTO lastfm_similar_artist (provider, artist_key, similar_key, similar_name, match) "
            "VALUES (:p, :k, 'otro', 'Otro', 0.5)"
        ),
        {"p": provider, "k": KEY},
    )


async def _insert_duration(connection, provider: str, source: str) -> None:
    await connection.execute(
        text(
            "INSERT INTO lastfm_track_duration (provider, artist_key, title_key, normalizer_version, duration_s, "
            "source, checked_at, expires_at) VALUES (:p, :k, :t, 1, 200, :s, now(), now() + interval '30 days')"
        ),
        {"p": provider, "k": KEY, "t": f"t-{source}", "s": source},
    )


async def _count(connection, table: str, provider: str) -> int:
    key_column = "tag_key" if table == "lastfm_tag_cache" else "artist_key"
    value = TAG if table == "lastfm_tag_cache" else KEY
    return (
        await connection.execute(
            text(f"SELECT count(*) FROM {table} WHERE provider = :p AND {key_column} = :k"),
            {"p": provider, "k": value},
        )
    ).scalar_one()


async def _constraints(connection) -> list[tuple[str, str]]:
    rows = await connection.execute(
        text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid::regclass::text = ANY(:tables) ORDER BY conname"
        ),
        {"tables": list(GRAPH_TABLES)},
    )
    return [tuple(row) for row in rows]


async def _grants(connection, role: str) -> dict[str, dict[str, set[str]]]:
    snapshot: dict[str, dict[str, set[str]]] = {}
    for table in GRAPH_TABLES:
        snapshot[table] = {
            privilege: await _usable_columns(connection, role, table, privilege)
            for privilege in ("SELECT", "INSERT", "UPDATE")
        }
    return snapshot


def _engine(settings: Settings):
    return create_async_engine(settings.owner_database_url, poolclass=NullPool)


async def test_0089_dos_proveedores_con_la_misma_clave_conviven(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        async with engine.begin() as connection:
            await _purge(connection)
            try:
                for provider in ("lastfm", "listenbrainz"):
                    await _insert_artist(connection, provider)
                    await _insert_similar(connection, provider)
                assert await _count(connection, "lastfm_artist_cache", "lastfm") == 1
                assert await _count(connection, "lastfm_artist_cache", "listenbrainz") == 1
                assert await _count(connection, "lastfm_similar_artist", "lastfm") == 1
                assert await _count(connection, "lastfm_similar_artist", "listenbrainz") == 1
            finally:
                await _purge(connection)
        async with engine.begin() as connection:
            await _insert_artist(connection, "lastfm")
            with pytest.raises(DBAPIError, match="lastfm_artist_cache_pkey"):
                async with connection.begin_nested():
                    await _insert_artist(connection, "lastfm")
            await _purge(connection)
    finally:
        await engine.dispose()


async def test_0089_cascade_solo_dentro_del_proveedor(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        async with engine.begin() as connection:
            await _purge(connection)
            try:
                for provider in ("lastfm", "listenbrainz"):
                    await _insert_artist(connection, provider)
                    await _insert_similar(connection, provider)
                await connection.execute(
                    text("DELETE FROM lastfm_artist_cache WHERE provider = 'lastfm' AND artist_key = :k"),
                    {"k": KEY},
                )
                assert await _count(connection, "lastfm_similar_artist", "lastfm") == 0
                assert await _count(connection, "lastfm_similar_artist", "listenbrainz") == 1
                assert await _count(connection, "lastfm_artist_cache", "listenbrainz") == 1
            finally:
                await _purge(connection)
    finally:
        await engine.dispose()


async def test_0089_check_rechaza_proveedor_desconocido_y_acepta_fuentes_nuevas(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        async with engine.begin() as connection:
            await _purge(connection)
            try:
                with pytest.raises(DBAPIError, match="ck_lastfm_artist_cache_provider"):
                    async with connection.begin_nested():
                        await _insert_artist(connection, "spotify")
                with pytest.raises(DBAPIError, match="ck_lastfm_track_duration_source"):
                    async with connection.begin_nested():
                        await _insert_duration(connection, "lastfm", "inventada")
                for source in NEW_DURATION_SOURCES:
                    await _insert_duration(connection, "listenbrainz", source)
                total = (
                    await connection.execute(
                        text("SELECT count(*) FROM lastfm_track_duration WHERE artist_key = :k"), {"k": KEY}
                    )
                ).scalar_one()
                assert total == len(NEW_DURATION_SOURCES)
            finally:
                await _purge(connection)
    finally:
        await engine.dispose()


async def test_0089_downgrade_aborta_con_filas_de_listenbrainz_y_deja_0089(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        async with engine.begin() as connection:
            await _purge(connection)
            await _insert_artist(connection, "listenbrainz")
        try:
            with pytest.raises(Exception, match="downgrade 0089 abortado: lastfm_artist_cache tiene filas de otro"):
                await downgrade_to(PREVIOUS)
            assert await _alembic_version(test_db_env) == "0089_graph_provider"
            async with engine.connect() as connection:
                assert any(name == "ck_lastfm_artist_cache_provider" for name, _ in await _constraints(connection))
        finally:
            async with engine.begin() as connection:
                await _purge(connection)
        async with engine.begin() as connection:
            await _insert_duration(connection, "lastfm", "top_recordings")
        try:
            with pytest.raises(Exception, match="downgrade 0089 abortado: lastfm_track_duration tiene un origen"):
                await downgrade_to(PREVIOUS)
            assert await _alembic_version(test_db_env) == "0089_graph_provider"
        finally:
            async with engine.begin() as connection:
                await _purge(connection)
    finally:
        await engine.dispose()
    await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()


async def test_0089_downgrade_limpio_y_reaplicar_dejan_las_mismas_restricciones_y_permisos(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        async with engine.begin() as connection:
            await _purge(connection)
        async with engine.connect() as connection:
            constraints_before = await _constraints(connection)
            grants_before = await _grants(connection, test_db_env.db_app.user)
        assert any(name == "fk_lastfm_similar_artist_lastfm_artist_cache" for name, _ in constraints_before)

        try:
            await downgrade_to(PREVIOUS)
            assert await _alembic_version(test_db_env) == PREVIOUS
            async with engine.connect() as connection:
                constraints_down = await _constraints(connection)
                assert constraints_down != constraints_before
                assert not any("provider" in definition for _, definition in constraints_down)
                app_select = await _usable_columns(
                    connection, test_db_env.db_app.user, "lastfm_track_duration", "SELECT"
                )
                assert "provider" not in app_select
        finally:
            await apply_migrations()
        assert await _alembic_version(test_db_env) == code_head_revision()
        async with engine.connect() as connection:
            assert await _constraints(connection) == constraints_before
            assert await _grants(connection, test_db_env.db_app.user) == grants_before

        await apply_migrations()
        await apply_migrations()
        async with engine.connect() as connection:
            assert await _constraints(connection) == constraints_before
            assert await _grants(connection, test_db_env.db_app.user) == grants_before
    finally:
        await engine.dispose()


async def test_0089_la_app_lee_provider_y_no_escribe_en_las_tablas_del_grafo(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = _engine(test_db_env)
    try:
        async with engine.connect() as connection:
            app = test_db_env.db_app.user
            select_columns = await _usable_columns(connection, app, "lastfm_track_duration", "SELECT")
            assert select_columns == {
                "provider", "artist_key", "title_key", "normalizer_version", "duration_s", "expires_at",
            }
            for table in GRAPH_TABLES:
                for privilege in ("INSERT", "UPDATE"):
                    assert await _usable_columns(connection, app, table, privilege) == set(), (table, privilege)
    finally:
        await engine.dispose()
