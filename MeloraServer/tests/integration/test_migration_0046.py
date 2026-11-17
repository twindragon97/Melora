"""Migración 0046 (M23a, CF9): permisos por columna y CHECK de `match` y `rate_per_second`.

`has_column_privilege` devuelve verdadero también por un permiso de tabla, así que comparar el conjunto
completo de columnas de cada tabla con lo esperado es lo que detecta un `GRANT` de tabla sobrante.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

# (tabla, privilegio) -> columnas que el rol puede usar, y ninguna más.
_WORKER_COLUMNS = {
    ("listen", "SELECT"): {"user_id", "track_id", "started_at"},
    ("track_like", "SELECT"): {"user_id", "track_id"},
    ("followed_artist", "SELECT"): {"user_id", "artist_id"},
    ("followed_external_artist", "SELECT"): {"user_id", "name"},
    # `merged_into_id` la añade la 0073 (M24d-2): el worker tiene que poder leer la redirección del
    # artista para resolver el artista vivo antes de crear pistas o referencias.
    ("artist", "SELECT"): {"id", "name_normalized", "merged_into_id"},
}
_API_COLUMNS = {
    # Ampliadas por la 0048 (M22b, m22b-loved-sync §3.4).
    ("personalization_signal", "SELECT"): {
        "user_id", "kind", "artist_key", "title_key", "artist_name", "title", "event_at",
        "normalizer_version",
    },
    ("lastfm_signal_sync", "SELECT"): {
        "user_id", "signal", "next_due_at", "last_success_at", "last_outcome",
        "consecutive_failures", "failing_since",
    },
    ("lastfm_signal_sync", "UPDATE"): {"next_due_at"},
    ("personalization_readiness", "SELECT"): {"user_id", "published_state", "reason_code", "evaluated_at"},
    ("personalization_readiness", "UPDATE"): {"next_eval_at"},
}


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


async def test_0046_el_worker_lee_solo_las_columnas_que_usa(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            for (table, privilege), expected in _WORKER_COLUMNS.items():
                usable = await _usable_columns(connection, test_db_env.db_worker.user, table, privilege)
                assert usable == expected, (table, privilege)
    finally:
        await engine.dispose()


async def test_0046_la_api_lee_y_actualiza_solo_las_columnas_que_usa(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            for (table, privilege), expected in _API_COLUMNS.items():
                usable = await _usable_columns(connection, test_db_env.db_app.user, table, privilege)
                assert usable == expected, (table, privilege)
            for table in ("personalization_signal", "lastfm_signal_sync", "personalization_readiness"):
                assert (
                    await connection.execute(
                        text("SELECT has_table_privilege(:r, :t, 'DELETE')"),
                        {"r": test_db_env.db_app.user, "t": table},
                    )
                ).scalar_one(), table
    finally:
        await engine.dispose()


async def test_0046_check_de_match_y_de_rate_per_second(test_db_env: Settings) -> None:
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        with pytest.raises(IntegrityError, match="ck_lastfm_similar_artist_match"):
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "INSERT INTO lastfm_artist_cache (artist_key, artist_name, normalizer_version) "
                        "VALUES ('t0046', 'T', 1)"
                    )
                )
                await connection.execute(
                    text(
                        "INSERT INTO lastfm_similar_artist (artist_key, similar_key, similar_name, match) "
                        "VALUES ('t0046', 's', 'S', 1.5)"
                    )
                )
        with pytest.raises(IntegrityError, match="ck_lastfm_instance_state_rate_per_second"):
            async with engine.begin() as connection:
                await connection.execute(text("UPDATE lastfm_instance_state SET rate_per_second = 0"))
    finally:
        await engine.dispose()
