"""Migraciones contra `melora_ci`: deben ser realmente idempotentes.

Aplicarlas dos veces debe dejar la misma revisión en `alembic_version` y
las mismas extensiones activas (ADR-0010 §3.3.7: "prohibido el patrón de
`ALTER TABLE` dentro de `try/except`"; la idempotencia real es lo que
sustituye a ese patrón).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM


async def _table_exists(settings: Settings, table_name: str) -> bool:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return bool(
                await connection.scalar(
                    text("SELECT to_regclass(:name) IS NOT NULL"), {"name": f"public.{table_name}"}
                )
            )
    finally:
        await engine.dispose()


async def _alembic_version(settings: Settings) -> str | None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            table_exists = await connection.scalar(
                text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
            )
            if not table_exists:
                return None
            return await connection.scalar(text("SELECT version_num FROM alembic_version"))
    finally:
        await engine.dispose()


async def _installed_extensions(settings: Settings) -> set[str]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT extname FROM pg_extension WHERE extname IN ('pg_trgm', 'unaccent')")
            )
            return {row[0] for row in result}
    finally:
        await engine.dispose()


async def test_applying_migrations_twice_is_idempotent(test_db_env: Settings) -> None:
    await apply_migrations()
    version_after_first_run = await _alembic_version(test_db_env)
    extensions_after_first_run = await _installed_extensions(test_db_env)

    await apply_migrations()
    version_after_second_run = await _alembic_version(test_db_env)
    extensions_after_second_run = await _installed_extensions(test_db_env)

    assert version_after_first_run == code_head_revision()
    assert version_after_first_run == version_after_second_run
    assert extensions_after_first_run == extensions_after_second_run == {"pg_trgm", "unaccent"}


async def test_downgrading_to_base_reverses_every_migration(test_db_env: Settings) -> None:
    """`downgrade()` de cada migración, ejecutado de verdad (revisión de código
    de M3, A7 punto 4): antes de esta prueba ningún `downgrade()` corría
    nunca -- ni siquiera el de `0001` -- así que un `downgrade()` roto no lo
    habría detectado nadie hasta el día de necesitarlo de verdad.

    Deja la base en `head` otra vez al terminar (con o sin fallo): las demás
    pruebas de integración de este módulo asumen el esquema migrado.
    """
    await apply_migrations()
    assert await _table_exists(test_db_env, "app_user") is True
    assert await _table_exists(test_db_env, "session") is True

    try:
        await downgrade_to("base")

        assert await _alembic_version(test_db_env) is None
        assert await _table_exists(test_db_env, "app_user") is False
        assert await _table_exists(test_db_env, "session") is False
        assert await _installed_extensions(test_db_env) == set()
    finally:
        await apply_migrations()

    assert await _alembic_version(test_db_env) == code_head_revision()
    assert await _table_exists(test_db_env, "app_user") is True
    assert await _installed_extensions(test_db_env) == {"pg_trgm", "unaccent"}


async def test_0019_recent_search_sube_y_baja_limpiamente(test_db_env: Settings) -> None:
    """`0019` crea `recent_search` y su downgrade la quita sin tocar `0018`."""
    await apply_migrations()
    assert await _table_exists(test_db_env, "recent_search") is True

    try:
        await downgrade_to("0018_local_search_unaccent")
        assert await _table_exists(test_db_env, "recent_search") is False
        assert await _alembic_version(test_db_env) == "0018_local_search_unaccent"
    finally:
        await apply_migrations()

    assert await _table_exists(test_db_env, "recent_search") is True
    assert await _alembic_version(test_db_env) == code_head_revision()


async def _seed_track_with_recording(connection, artist_id, *, title: str, video_id: str):
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track "
            "(id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
            " version_type, explicitness, version_label, is_official_audio, "
            " variant_key, normalizer_version, created_at) "
            "VALUES (:id, :title, :title, :artist_id, 200000, 'original', 'explicit', '', "
            " true, :variant_key, 1, now())"
        ),
        {
            "id": track_id,
            "title": title,
            "artist_id": artist_id,
            "variant_key": f"0020-{track_id}",
        },
    )
    await connection.execute(
        text(
            "INSERT INTO track_recording (id, track_id, video_id, confidence) "
            "VALUES (:id, :track_id, :video_id, 'asserted')"
        ),
        {"id": uuid.uuid4(), "track_id": track_id, "video_id": video_id},
    )
    return track_id


async def _index_is_unique(settings: Settings, index_name: str) -> bool | None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(
                text(
                    "SELECT i.indisunique FROM pg_index i "
                    "JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = :name"
                ),
                {"name": index_name},
            )
    finally:
        await engine.dispose()


async def test_0020_falla_listando_los_video_id_repetidos(test_db_env: Settings) -> None:
    """Con dos grabaciones del mismo `video_id` el upgrade falla y el error
    lista el `video_id`, los dos `track_id` y sus títulos (ADR-0020 §4.2.1)."""
    await apply_migrations()
    await downgrade_to("0019_recent_search")
    artist_id = uuid.uuid4()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, "
                    "created_at) VALUES (:id, 'A0020', 'a0020', 1, now())"
                ),
                {"id": artist_id},
            )
            first = await _seed_track_with_recording(
                connection, artist_id, title="Primera 0020", video_id="dupVideo020"
            )
            second = await _seed_track_with_recording(
                connection, artist_id, title="Segunda 0020", video_id="dupVideo020"
            )
        try:
            with pytest.raises(Exception) as raised:
                await apply_migrations()
            message = str(raised.value)
            assert "dupVideo020" in message
            assert str(first) in message and str(second) in message
            assert "Primera 0020" in message and "Segunda 0020" in message
            assert await _alembic_version(test_db_env) == "0019_recent_search"
        finally:
            async with engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM track WHERE id = ANY(:ids)"), {"ids": [first, second]}
                )
                await connection.execute(
                    text("DELETE FROM artist WHERE id = :id"), {"id": artist_id}
                )
            await apply_migrations()
    finally:
        await engine.dispose()
    assert await _alembic_version(test_db_env) == code_head_revision()


async def test_0020_sube_sin_repetidos_rechaza_el_segundo_insert_y_baja_limpiamente(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    assert await _index_is_unique(test_db_env, "ux_track_recording_video") is True
    assert await _index_is_unique(test_db_env, "ix_track_recording_video") is None

    artist_id = uuid.uuid4()
    track_ids: list[uuid.UUID] = []
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "INSERT INTO artist (id, name, name_normalized, normalizer_version, "
                        "created_at) VALUES (:id, 'A0020b', 'a0020b', 1, now())"
                    ),
                    {"id": artist_id},
                )
                track_ids.append(
                    await _seed_track_with_recording(
                        connection, artist_id, title="Uno", video_id="uniqueVideo020"
                    )
                )
            with pytest.raises(IntegrityError):
                async with engine.begin() as connection:
                    await _seed_track_with_recording(
                        connection, artist_id, title="Dos", video_id="uniqueVideo020"
                    )
        finally:
            async with engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :id"), {"id": artist_id}
                )
                await connection.execute(
                    text("DELETE FROM artist WHERE id = :id"), {"id": artist_id}
                )
    finally:
        await engine.dispose()

    try:
        await downgrade_to("0019_recent_search")
        assert await _index_is_unique(test_db_env, "ux_track_recording_video") is None
        assert await _index_is_unique(test_db_env, "ix_track_recording_video") is False
    finally:
        await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()


_OLD_DISCARD_REASONS = (
    "no_video_id",
    "negative_keyword",
    "title_mismatch",
    "artist_mismatch",
    "duration_out_of_range",
    "unavailable",
)
_CHECK_VIOLATION = "23514"


async def _insert_resolution(connection) -> uuid.UUID:
    resolution_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO match_resolution "
            "(id, target_title, target_artists, request_kind, state) "
            "VALUES (:id, 't0021', '[]'::jsonb, 'user_play', 'no_candidates')"
        ),
        {"id": resolution_id},
    )
    return resolution_id


async def _insert_candidate(
    engine, resolution_id: uuid.UUID, *, reason: str | None, score: int | None
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO match_candidate "
                "(id, resolution_id, video_id, title, artists, stage, score, discard_reason) "
                "VALUES (:id, :rid, :video, 't', '[]'::jsonb, 'search', :score, :reason)"
            ),
            {
                "id": uuid.uuid4(),
                "rid": resolution_id,
                "video": uuid.uuid4().hex[:11],
                "score": score,
                "reason": reason,
            },
        )


async def _delete_resolution(engine, resolution_id: uuid.UUID) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM match_resolution WHERE id = :id"), {"id": resolution_id}
        )


async def _assert_check_violation(engine, resolution_id, *, reason, score) -> None:
    with pytest.raises(IntegrityError) as raised:
        await _insert_candidate(engine, resolution_id, reason=reason, score=score)
    assert raised.value.orig.sqlstate == _CHECK_VIOLATION


async def test_0021_admite_el_motivo_nuevo_solo_con_score_y_mantiene_la_regla_vieja(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0020_recording_video_unique")
    await apply_migrations()  # ejecuta el upgrade de 0021, no solo el estado ya aplicado
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            resolution_id = await _insert_resolution(connection)
        try:
            await _insert_candidate(
                engine, resolution_id, reason="taken_by_other_track", score=88
            )
            await _assert_check_violation(
                engine, resolution_id, reason="taken_by_other_track", score=None
            )
            for reason in _OLD_DISCARD_REASONS:
                await _assert_check_violation(engine, resolution_id, reason=reason, score=90)
                await _insert_candidate(engine, resolution_id, reason=reason, score=None)
            await _assert_check_violation(engine, resolution_id, reason=None, score=None)
            await _assert_check_violation(engine, resolution_id, reason="inventado", score=None)
            await _insert_candidate(engine, resolution_id, reason=None, score=90)
        finally:
            await _delete_resolution(engine, resolution_id)
    finally:
        await engine.dispose()


async def test_0021_downgrade_falla_contando_las_filas_del_motivo_nuevo_y_sin_ellas_baja(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            resolution_id = await _insert_resolution(connection)
        try:
            await _insert_candidate(
                engine, resolution_id, reason="taken_by_other_track", score=70
            )
            await _insert_candidate(
                engine, resolution_id, reason="taken_by_other_track", score=71
            )
            with pytest.raises(Exception) as raised:
                await downgrade_to("0020_recording_video_unique")
            message = str(raised.value)
            assert "2 fila(s)" in message and "taken_by_other_track" in message
            assert await _alembic_version(test_db_env) == code_head_revision()

            async with engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM match_candidate WHERE discard_reason = :r"),
                    {"r": "taken_by_other_track"},
                )
            await downgrade_to("0020_recording_video_unique")
            assert await _alembic_version(test_db_env) == "0020_recording_video_unique"

            # CHECK de 0011 restaurados: el motivo nuevo ya no existe.
            await _assert_check_violation(
                engine, resolution_id, reason="taken_by_other_track", score=88
            )
            await _assert_check_violation(engine, resolution_id, reason="unavailable", score=90)
            await _assert_check_violation(engine, resolution_id, reason=None, score=None)
            await _insert_candidate(engine, resolution_id, reason="unavailable", score=None)
        finally:
            await _delete_resolution(engine, resolution_id)
            await apply_migrations()
    finally:
        await engine.dispose()
    assert await _alembic_version(test_db_env) == code_head_revision()


_GRANT_TABLES = ("artist", "track", "track_artist")


async def _as_app(settings: Settings, statement: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(statement), params or {})
    finally:
        await engine.dispose()


async def _assert_permission_denied(settings: Settings, statement: str, params=None) -> None:
    with pytest.raises(Exception) as raised:
        await _as_app(settings, statement, params)
    assert "permission denied" in str(raised.value)


async def _app_insert_catalog_rows(settings: Settings, tag: str) -> uuid.UUID:
    artist_id, track_id = uuid.uuid4(), uuid.uuid4()
    await _as_app(
        settings,
        "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
        "VALUES (:a, :n, :n, 1, now())",
        {"a": artist_id, "n": tag},
    )
    await _as_app(
        settings,
        "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
        "duration_ms_canonical, version_type, explicitness, version_label, "
        "is_official_audio, variant_key, normalizer_version, created_at) "
        "VALUES (:t, :n, :n, :a, 200000, 'original', 'explicit', '', true, :vk, 1, now())",
        {"t": track_id, "a": artist_id, "n": tag, "vk": f"{tag}-{track_id}"},
    )
    await _as_app(
        settings,
        "INSERT INTO track_artist (track_id, artist_id, role, position) "
        "VALUES (:t, :a, 'primary', 0)",
        {"t": track_id, "a": artist_id},
    )
    return artist_id


async def _delete_catalog_rows_as_owner(settings: Settings, artist_id: uuid.UUID) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
            )
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
    finally:
        await engine.dispose()


async def test_0022_la_aplicacion_inserta_pero_no_actualiza_ni_borra_catalogo(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0021_match_discard_taken")
    await apply_migrations()  # ejecuta el upgrade de 0022
    artist_id = await _app_insert_catalog_rows(test_db_env, "t0022")
    try:
        missing = uuid.uuid4()
        statements = {
            "artist": ("UPDATE artist SET name = 'x' WHERE id = :i", "DELETE FROM artist WHERE id = :i"),
            "track": ("UPDATE track SET title = 'x' WHERE id = :i", "DELETE FROM track WHERE id = :i"),
            "track_artist": (
                "UPDATE track_artist SET position = 1 WHERE track_id = :i",
                "DELETE FROM track_artist WHERE track_id = :i",
            ),
        }
        for update_sql, delete_sql in statements.values():
            await _assert_permission_denied(test_db_env, update_sql, {"i": missing})
            await _assert_permission_denied(test_db_env, delete_sql, {"i": missing})
    finally:
        await _delete_catalog_rows_as_owner(test_db_env, artist_id)

    try:
        await downgrade_to("0021_match_discard_taken")
        for table in _GRANT_TABLES:
            await _as_app(test_db_env, f"SELECT 1 FROM {table} LIMIT 1")
        for insert_sql in (
            "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
            "VALUES (:a, 'n', 'n', 1, now())",
            "INSERT INTO track (id) VALUES (:a)",
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:a, :a, 'primary', 0)",
        ):
            await _assert_permission_denied(test_db_env, insert_sql, {"a": uuid.uuid4()})
    finally:
        await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()


async def _app_insert_listen_probe(settings: Settings, user_id, track_id, *, played_ms, duration_ms):
    await _as_app(
        settings,
        "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, "
        "played_ms, duration_ms, context_kind) "
        "VALUES (:id, :u, :c, :t, now(), :p, :d, 'other')",
        {
            "id": uuid.uuid4(),
            "u": user_id,
            "c": uuid.uuid4(),
            "t": track_id,
            "p": played_ms,
            "d": duration_ms,
        },
    )


async def test_0023_listen_rechaza_lo_que_no_cuenta_y_app_no_actualiza(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0022_catalog_insert_grant")
    await apply_migrations()  # ejecuta el upgrade de 0023
    user_id, artist_id = uuid.uuid4(), uuid.uuid4()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
                    "created_at, updated_at, subject_digest, digest_key_version) "
                    f"VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"u0023{user_id.hex[:8]}"},
            )
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:a, 'a0023', 'a0023', 1, now())"
                ),
                {"a": artist_id},
            )
            track_id = await _seed_track_with_recording(
                connection, artist_id, title="t0023", video_id=f"v0023{user_id.hex[:6]}"
            )
        try:
            # Cuenta: 200 s reproducidos de 200 s (>= LEAST(100 s, 240 s)).
            await _app_insert_listen_probe(
                test_db_env, user_id, track_id, played_ms=200000, duration_ms=200000
            )
            for played_ms, duration_ms in (
                (20000, 30000),  # la pista no supera los 30 s
                (99999, 200000),  # menos de la mitad
                (239999, 600000),  # menos de 4 min en una pista larga
                (210000, 200000),  # mas de duration + 5 s
            ):
                with pytest.raises(Exception) as raised:
                    await _app_insert_listen_probe(
                        test_db_env, user_id, track_id, played_ms=played_ms, duration_ms=duration_ms
                    )
                assert "ck_listen_counts" in str(raised.value)

            missing = uuid.uuid4()
            await _assert_permission_denied(
                test_db_env, "UPDATE listen SET played_ms = 1 WHERE id = :i", {"i": missing}
            )
            # 0065 (M24a-5, borrar usuario) concede DELETE a la app sobre listen; UPDATE sigue denegado.
            await _as_app(test_db_env, "DELETE FROM listen WHERE id = :i", {"i": missing})
        finally:
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
    finally:
        await engine.dispose()


async def test_0024_playlist_checks_posicion_diferida_y_delete_de_app_desde_0065(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0023_listen")
    await apply_migrations()  # ejecuta el upgrade de 0024
    user_id, artist_id, playlist_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    insert_playlist = (
        "INSERT INTO playlist (id, user_id, name, description) VALUES (:id, :u, :n, :d)"
    )
    insert_item = (
        "INSERT INTO playlist_item (id, playlist_id, track_id, position) "
        "VALUES (:id, :p, :t, :pos)"
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
                    "created_at, updated_at, subject_digest, digest_key_version) "
                    f"VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"u0024{user_id.hex[:8]}"},
            )
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:a, 'a0024', 'a0024', 1, now())"
                ),
                {"a": artist_id},
            )
            track_id = await _seed_track_with_recording(
                connection, artist_id, title="t0024", video_id=f"v0024{user_id.hex[:6]}"
            )
        try:
            # Longitudes: 1 y 100 caben; 0 y 101 no; descripcion NULL, 1 y 300 caben; 0 y 301 no.
            for name, description in (("n", None), ("x" * 100, "d"), ("ok", "y" * 300)):
                async with engine.begin() as connection:
                    await connection.execute(
                        text(insert_playlist),
                        {"id": uuid.uuid4(), "u": user_id, "n": name, "d": description},
                    )
            for name, description, check in (
                ("", None, "ck_playlist_name_length"),
                ("x" * 101, None, "ck_playlist_name_length"),
                ("ok", "", "ck_playlist_description_length"),
                ("ok", "y" * 301, "ck_playlist_description_length"),
            ):
                with pytest.raises(IntegrityError) as raised:
                    async with engine.begin() as connection:
                        await connection.execute(
                            text(insert_playlist),
                            {"id": uuid.uuid4(), "u": user_id, "n": name, "d": description},
                        )
                assert check in str(raised.value)

            async with engine.begin() as connection:
                await connection.execute(
                    text(insert_playlist), {"id": playlist_id, "u": user_id, "n": "p", "d": None}
                )
                # La misma pista dos veces en la misma playlist cabe (D-175).
                for position in (0, 1):
                    await connection.execute(
                        text(insert_item),
                        {"id": uuid.uuid4(), "p": playlist_id, "t": track_id, "pos": position},
                    )
            # Intercambiar posiciones dentro de una transaccion no choca a mitad.
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "UPDATE playlist_item SET position = CASE position WHEN 0 THEN 1 ELSE 0 END "
                        "WHERE playlist_id = :p"
                    ),
                    {"p": playlist_id},
                )
            # Pero al confirmar, la unicidad se aplica.
            with pytest.raises(IntegrityError) as raised:
                async with engine.begin() as connection:
                    await connection.execute(
                        text(insert_item),
                        {"id": uuid.uuid4(), "p": playlist_id, "t": track_id, "pos": 1},
                    )
            assert "uq_playlist_item_position" in str(raised.value)

            await _as_app(test_db_env, "UPDATE playlist SET revision = 2 WHERE id = :i", {"i": playlist_id})
            # 0065 (M24a-5, borrar usuario) concede DELETE a la app sobre playlist. playlist_item ya lo
            # tenia desde 0024.
            await _as_app(
                test_db_env, "DELETE FROM playlist_item WHERE playlist_id = :i", {"i": playlist_id}
            )
            await _as_app(test_db_env, "DELETE FROM playlist WHERE id = :i", {"i": playlist_id})
        finally:
            async with engine.begin() as connection:
                # La cascada app_user -> playlist -> playlist_item hace el resto.
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
    finally:
        await engine.dispose()


async def test_0025_listen_playlist_context_coherencia_set_null_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0024_playlist")
    await apply_migrations()  # ejecuta el upgrade de 0025
    user_id, artist_id, playlist_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    insert_listen = (
        "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, "
        "played_ms, duration_ms, context_kind, context_genre, context_playlist_id) "
        "VALUES (:id, :u, :c, :t, now(), 200000, 200000, :k, :g, :p)"
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
                    "created_at, updated_at, subject_digest, digest_key_version) "
                    f"VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"u0025{user_id.hex[:8]}"},
            )
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:a, 'a0025', 'a0025', 1, now())"
                ),
                {"a": artist_id},
            )
            track_id = await _seed_track_with_recording(
                connection, artist_id, title="t0025", video_id=f"v0025{user_id.hex[:6]}"
            )
            await connection.execute(
                text("INSERT INTO playlist (id, user_id, name) VALUES (:p, :u, 'p')"),
                {"p": playlist_id, "u": user_id},
            )

        async def insert(kind: str, *, genre: str | None, playlist: uuid.UUID | None) -> uuid.UUID:
            listen_id = uuid.uuid4()
            async with engine.begin() as connection:
                await connection.execute(
                    text(insert_listen),
                    {
                        "id": listen_id,
                        "u": user_id,
                        "c": uuid.uuid4(),
                        "t": track_id,
                        "k": kind,
                        "g": genre,
                        "p": playlist,
                    },
                )
            return listen_id

        try:
            # `playlist` con su id cabe, y tambien sin id (como album sin id).
            with_playlist = await insert("playlist", genre=None, playlist=playlist_id)
            await insert("playlist", genre=None, playlist=None)
            for kind, genre, playlist in (
                ("other", None, playlist_id),  # el resto exige context_playlist_id nulo
                ("album", None, playlist_id),
                ("playlist", "rock", playlist_id),  # playlist exige los demas nulos
                ("podcast", None, None),  # fuera de ck_listen_context_kind
            ):
                with pytest.raises(IntegrityError) as raised:
                    await insert(kind, genre=genre, playlist=playlist)
                assert "ck_listen_context_" in str(raised.value)

            # ON DELETE SET NULL: la fila sobrevive con el id a NULL.
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM playlist WHERE id = :p"), {"p": playlist_id})
                row = (
                    await connection.execute(
                        text("SELECT context_kind, context_playlist_id FROM listen WHERE id = :i"),
                        {"i": with_playlist},
                    )
                ).one()
            assert (row.context_kind, row.context_playlist_id) == ("playlist", None)

            # El downgrade falla mientras haya escuchas `playlist` (docstring de 0025).
            with pytest.raises(Exception):
                await downgrade_to("0024_playlist")
            async with engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM listen WHERE context_kind = 'playlist' AND user_id = :u"),
                    {"u": user_id},
                )
            await downgrade_to("0024_playlist")
            async with engine.begin() as connection:
                columns = await connection.execute(
                    text(
                        "SELECT 1 FROM information_schema.columns "
                        "WHERE table_name = 'listen' AND column_name = 'context_playlist_id'"
                    )
                )
                assert columns.first() is None
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
    finally:
        await engine.dispose()


_PLAYLIST_INDEXES = ("ix_listen_context_playlist", "ix_playlist_user", "ix_listen_user_track")
_PLAYLIST_TEXT_CHECKS = (
    "ck_playlist_name_trimmed",
    "ck_playlist_name_no_control",
    "ck_playlist_description_trimmed",
    "ck_playlist_description_no_control",
)


async def _playlist_indexes(engine) -> dict[str, str]:
    async with engine.begin() as connection:
        return {
            row.indexname: row.indexdef
            for row in await connection.execute(
                text("SELECT indexname, indexdef FROM pg_indexes WHERE indexname = ANY(:names)"),
                {"names": list(_PLAYLIST_INDEXES)},
            )
        }


async def _playlist_text_checks(engine) -> set[str]:
    async with engine.begin() as connection:
        return {
            row.conname
            for row in await connection.execute(
                text("SELECT conname FROM pg_constraint WHERE conname = ANY(:names)"),
                {"names": list(_PLAYLIST_TEXT_CHECKS)},
            )
        }


async def test_head_tiene_los_tres_indices_y_los_cuatro_check_de_texto_de_playlist(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        assert set(await _playlist_indexes(engine)) == set(_PLAYLIST_INDEXES)
        assert await _playlist_text_checks(engine) == set(_PLAYLIST_TEXT_CHECKS)
    finally:
        await engine.dispose()


async def test_0026_indices_y_check_de_texto_de_playlist_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0025_listen_playlist_context")
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    user_id = uuid.uuid4()
    try:
        # En la 0025 no hay nada de esto: lo trae la 0026 y nada más.
        assert await _playlist_indexes(engine) == {}
        assert await _playlist_text_checks(engine) == set()

        await apply_migrations()  # ejecuta el upgrade de 0026

        indexes = await _playlist_indexes(engine)
        assert set(indexes) == set(_PLAYLIST_INDEXES)
        assert "WHERE (context_playlist_id IS NOT NULL)" in indexes["ix_listen_context_playlist"]
        assert "(user_id)" in indexes["ix_playlist_user"]
        assert "WHERE" not in indexes["ix_playlist_user"]
        assert "(track_id, user_id)" in indexes["ix_listen_user_track"]
        assert await _playlist_text_checks(engine) == set(_PLAYLIST_TEXT_CHECKS)

        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
                        "created_at, updated_at, subject_digest, digest_key_version) "
                        f"VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                    ),
                    {"id": user_id, "n": f"u0026{user_id.hex[:8]}"},
                )
            # CHECK de texto: lo que el servicio acepta cabe, el resto no.
            insert_playlist = "INSERT INTO playlist (id, user_id, name, description) VALUES (:i, :u, :n, :d)"
            for name, description in (
                ("Canción ñandú 🎵", "descripción — con acentos"),
                ("x", None),
            ):
                async with engine.begin() as connection:
                    await connection.execute(
                        text(insert_playlist),
                        {"i": uuid.uuid4(), "u": user_id, "n": name, "d": description},
                    )
            for name, description, constraint in (
                (" p", None, "ck_playlist_name_trimmed"),
                ("p ", None, "ck_playlist_name_trimmed"),
                ("p\x01q", None, "ck_playlist_name_no_control"),
                ("p\x7fq", None, "ck_playlist_name_no_control"),
                ("p\x85q", None, "ck_playlist_name_no_control"),
                ("p\x9fq", None, "ck_playlist_name_no_control"),
                ("p", " d", "ck_playlist_description_trimmed"),
                ("p", "d\x01", "ck_playlist_description_no_control"),
            ):
                with pytest.raises(IntegrityError) as raised:
                    async with engine.begin() as connection:
                        await connection.execute(
                            text(insert_playlist),
                            {"i": uuid.uuid4(), "u": user_id, "n": name, "d": description},
                        )
                assert constraint in str(raised.value)

            await downgrade_to("0025_listen_playlist_context")
            assert await _playlist_indexes(engine) == {}
            assert await _playlist_text_checks(engine) == set()
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
    finally:
        await engine.dispose()


_SAVE_TABLES_0027 = {
    # tabla: (columna de la entidad, tabla de la entidad, columna de fecha, indice de listado, indice de entidad)
    "track_like": ("track_id", "track", "liked_at", "ix_track_like_user_liked", "ix_track_like_track"),
    "saved_album": ("album_id", "album", "saved_at", "ix_saved_album_user_saved", "ix_saved_album_album"),
    "followed_artist": (
        "artist_id",
        "artist",
        "followed_at",
        "ix_followed_artist_user_followed",
        "ix_followed_artist_artist",
    ),
}


async def _foreign_key_actions(engine, table: str) -> dict[str, str]:
    """Columna -> `confdeltype` (`c` CASCADE, `r` RESTRICT) de las FK de `table`."""
    async with engine.begin() as connection:
        rows = await connection.execute(
            text(
                "SELECT a.attname, c.confdeltype::text AS confdeltype FROM pg_constraint c "
                "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
                "WHERE c.contype = 'f' AND c.conrelid = to_regclass(:t)"
            ),
            {"t": f"public.{table}"},
        )
        return {row.attname: row.confdeltype for row in rows}


async def _seed_user_artist_track_album(connection, tag: str) -> tuple[uuid.UUID, ...]:
    user_id, artist_id, album_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    # Este ayudante lo usan pruebas con la base en head (donde la migración 0055 exige el digest
    # del sujeto) y pruebas con la base bajada a revisiones anteriores (donde las columnas no
    # existen): se añaden sólo si la columna está en la base activa.
    has_digest = (
        await connection.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'app_user' "
                "AND column_name = 'subject_digest')"
            )
        )
    ).scalar_one()
    digest_columns = ", subject_digest, digest_key_version" if has_digest else ""
    digest_values = f", {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1" if has_digest else ""
    await connection.execute(
        text(
            "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
            f"created_at, updated_at{digest_columns}) "
            f"VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(){digest_values})"
        ),
        {"id": user_id, "n": f"u0027{user_id.hex[:8]}"},
    )
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
            "VALUES (:a, :n, :n, 1, now())"
        ),
        {"a": artist_id, "n": tag},
    )
    track_id = await _seed_track_with_recording(
        connection, artist_id, title=tag, video_id=f"v0027{user_id.hex[:6]}"
    )
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, created_at) "
            "VALUES (:id, :n, :n, :a, NULL, 'album', 'standard', NULL, 1, now())"
        ),
        {"id": album_id, "a": artist_id, "n": tag},
    )
    return user_id, artist_id, track_id, album_id


async def test_0027_tablas_de_guardados_pk_fk_indices_grant_sin_update_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0026_playlist_idx_and_checks")
    for table in _SAVE_TABLES_0027:
        assert not await _table_exists(test_db_env, table)
    await apply_migrations()  # ejecuta el upgrade de 0027
    assert await _alembic_version(test_db_env) == code_head_revision()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            user_id, artist_id, track_id, album_id = await _seed_user_artist_track_album(
                connection, "t0027"
            )
        entity_ids = {"track_id": track_id, "album_id": album_id, "artist_id": artist_id}
        try:
            async with engine.begin() as connection:
                indexes = {
                    row.indexname: row.indexdef
                    for row in await connection.execute(
                        text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = ANY(:t)"),
                        {"t": list(_SAVE_TABLES_0027)},
                    )
                }
            for table, (entity_column, entity_table, date_column, list_index, entity_index) in (
                _SAVE_TABLES_0027.items()
            ):
                # FK: usuario CASCADE, entidad RESTRICT.
                assert await _foreign_key_actions(engine, table) == {"user_id": "c", entity_column: "r"}
                # Indices: el keyset del listado y el de la entidad (lo necesita el RESTRICT).
                assert f"(user_id, {date_column} DESC, {entity_column} DESC)" in indexes[list_index]
                assert f"({entity_column})" in indexes[entity_index]
                assert f"pk_{table}" in indexes

                # La unicidad es la clave primaria; la fecha la pone el servidor.
                insert = f"INSERT INTO {table} (user_id, {entity_column}) VALUES (:u, :e)"
                params = {"u": user_id, "e": entity_ids[entity_column]}
                async with engine.begin() as connection:
                    await connection.execute(text(insert), params)
                with pytest.raises(IntegrityError) as raised:
                    async with engine.begin() as connection:
                        await connection.execute(text(insert), params)
                assert f"pk_{table}" in str(raised.value)
                async with engine.begin() as connection:
                    await connection.execute(text(insert + " ON CONFLICT DO NOTHING"), params)
                    assert (
                        await connection.scalar(
                            text(f"SELECT {date_column} IS NOT NULL FROM {table}")
                        )
                        is True
                    )

                # La entidad no se puede borrar mientras alguien la guarde.
                with pytest.raises(IntegrityError) as raised:
                    async with engine.begin() as connection:
                        await connection.execute(
                            text(f"DELETE FROM {entity_table} WHERE id = :e"), {"e": params["e"]}
                        )
                assert "violates foreign key constraint" in str(raised.value)

                # Privilegios de la aplicacion: SELECT, INSERT y DELETE; nada de UPDATE.
                await _as_app(test_db_env, f"SELECT 1 FROM {table} LIMIT 1")
                await _assert_permission_denied(
                    test_db_env,
                    f"UPDATE {table} SET {date_column} = now() WHERE user_id = :u",
                    {"u": user_id},
                )
                await _as_app(test_db_env, f"DELETE FROM {table} WHERE user_id = :u", {"u": user_id})
                await _as_app(test_db_env, insert, params)

            # Borrar al usuario arrastra sus guardados (D-24).
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                for table in _SAVE_TABLES_0027:
                    assert await connection.scalar(text(f"SELECT count(*) FROM {table}")) == 0

            await downgrade_to("0026_playlist_idx_and_checks")
            for table in _SAVE_TABLES_0027:
                assert not await _table_exists(test_db_env, table)
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
    finally:
        await engine.dispose()


async def test_0028_liked_songs_coherencia_y_downgrade_falla_con_escuchas_liked_songs(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0027_library_saves")
    await apply_migrations()  # ejecuta el upgrade de 0028
    assert await _alembic_version(test_db_env) == code_head_revision()
    user_id, artist_id, album_id, playlist_id = (uuid.uuid4() for _ in range(4))
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    insert_listen = (
        "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, "
        "played_ms, duration_ms, context_kind, context_album_id, context_artist_id, "
        "context_genre, context_playlist_id) "
        "VALUES (:id, :u, :c, :t, now(), 200000, 200000, :k, :al, :ar, :g, :p)"
    )
    try:
        async with engine.begin() as connection:
            user_id, artist_id, track_id, album_id = await _seed_user_artist_track_album(
                connection, "t0028"
            )
            await connection.execute(
                text("INSERT INTO playlist (id, user_id, name) VALUES (:p, :u, 'p')"),
                {"p": playlist_id, "u": user_id},
            )

        async def insert(kind: str, **context: object) -> None:
            params = {"al": None, "ar": None, "g": None, "p": None} | {
                key: value for key, value in context.items()
            }
            async with engine.begin() as connection:
                await connection.execute(
                    text(insert_listen),
                    {
                        "id": uuid.uuid4(),
                        "u": user_id,
                        "c": uuid.uuid4(),
                        "t": track_id,
                        "k": kind,
                        **params,
                    },
                )

        try:
            await insert("liked_songs")
            for context in (
                {"al": album_id},
                {"ar": artist_id},
                {"g": "rock"},
                {"p": playlist_id},
            ):
                with pytest.raises(IntegrityError) as raised:
                    await insert("liked_songs", **context)
                assert "ck_listen_context_coherence" in str(raised.value)
            # Los otros contextos siguen como estaban.
            await insert("playlist", p=playlist_id)
            with pytest.raises(IntegrityError) as raised:
                await insert("podcast")
            assert "ck_listen_context_" in str(raised.value)

            # El downgrade falla mientras haya escuchas `liked_songs` (docstring de 0028).
            with pytest.raises(Exception):
                await downgrade_to("0027_library_saves")
            async with engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM listen WHERE context_kind = 'liked_songs' AND user_id = :u"),
                    {"u": user_id},
                )
            await downgrade_to("0027_library_saves")
            with pytest.raises(IntegrityError) as raised:
                await insert("liked_songs")
            assert "ck_listen_context_" in str(raised.value)
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
    finally:
        await engine.dispose()


_EXTERNAL_TABLES_0029 = {
    # tabla: (columnas de texto obligatorias, columna de fecha, indice de listado)
    "followed_external_artist": (("name",), "followed_at", "ix_followed_external_artist_user_followed"),
    "saved_external_album": (("title",), "saved_at", "ix_saved_external_album_user_saved"),
}


async def test_0029_externos_en_biblioteca_tablas_checks_grants_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0028_listen_liked_songs_context")
    for table in _EXTERNAL_TABLES_0029:
        assert not await _table_exists(test_db_env, table)
    assert not await _table_exists(test_db_env, "album_provider_ref")
    await apply_migrations()  # ejecuta el upgrade de 0029
    assert await _alembic_version(test_db_env) == code_head_revision()
    # La 0041 elimina `saved_external_album`: el comportamiento de la 0029 se comprueba
    # en la 0040, la última revisión en que la tabla existe.
    await downgrade_to("0040_album_provider_ref")
    assert await _alembic_version(test_db_env) == "0040_album_provider_ref"
    # `album_provider_ref` existe desde la 0040; antes de ella (arriba) no existía.

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            user_id, artist_id, track_id, album_id = await _seed_user_artist_track_album(
                connection, "t0029"
            )
        try:
            for table, (text_columns, date_column, list_index) in _EXTERNAL_TABLES_0029.items():
                # FK al usuario con CASCADE; PK, indice del listado.
                assert await _foreign_key_actions(engine, table) == {"user_id": "c", "artwork_id": "r"}  # artwork_id: 0039
                async with engine.begin() as connection:
                    indexes = {
                        row.indexname: row.indexdef
                        for row in await connection.execute(
                            text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = :t"),
                            {"t": table},
                        )
                    }
                assert f"pk_{table}" in indexes
                assert f"(user_id, {date_column} DESC, id DESC)" in indexes[list_index]

                text_column = text_columns[0]
                insert = (
                    f"INSERT INTO {table} (id, user_id, provider, browse_id, {text_column}) "
                    "VALUES (:i, :u, :p, :b, :n)"
                )
                ok = {
                    "i": uuid.uuid4(),
                    "u": user_id,
                    "p": "youtube_music",
                    "b": "UC" + "x" * 22,
                    "n": "N",
                }
                async with engine.begin() as connection:
                    await connection.execute(text(insert), ok)
                    assert (
                        await connection.scalar(
                            text(f"SELECT {date_column} IS NOT NULL FROM {table}")
                        )
                        is True
                    )
                with pytest.raises(IntegrityError) as raised:  # la unicidad es la PK
                    async with engine.begin() as connection:
                        await connection.execute(text(insert), ok | {"i": uuid.uuid4()})
                assert f"pk_{table}" in str(raised.value)
                with pytest.raises(IntegrityError):  # el id tambien es unico
                    async with engine.begin() as connection:
                        await connection.execute(text(insert), ok | {"b": "UC" + "y" * 22})
                for bad in (
                    {"p": "spotify"},
                    {"b": ""},
                    {"b": "x" * 65},
                    {"n": ""},
                    {"n": "x" * 501},
                ):
                    with pytest.raises(IntegrityError) as raised:
                        async with engine.begin() as connection:
                            await connection.execute(
                                text(insert), ok | {"i": uuid.uuid4(), "b": "UCz"} | bad
                            )
                    assert f"ck_{table}" in str(raised.value)

                # Privilegios de la aplicacion: SELECT, INSERT y DELETE; nada de UPDATE.
                await _as_app(test_db_env, f"SELECT 1 FROM {table} LIMIT 1")
                await _assert_permission_denied(
                    test_db_env,
                    f"UPDATE {table} SET {text_column} = 'z' WHERE user_id = :u",
                    {"u": user_id},
                )
                await _as_app(test_db_env, f"DELETE FROM {table} WHERE user_id = :u", {"u": user_id})
                if table == "saved_external_album":
                    # La 0040 retira el INSERT de la app sobre esta tabla.
                    await _assert_permission_denied(
                        test_db_env, insert, ok | {"i": uuid.uuid4()}
                    )
                else:
                    await _as_app(test_db_env, insert, ok | {"i": uuid.uuid4()})

            # `artist_name` del album es opcional, pero si existe tiene longitud.
            album_insert = (
                "INSERT INTO saved_external_album (id, user_id, provider, browse_id, title, artist_name) "
                "VALUES (:i, :u, 'youtube_music', :b, 't', :a)"
            )
            async with engine.begin() as connection:
                await connection.execute(
                    text(album_insert), {"i": uuid.uuid4(), "u": user_id, "b": "MPREb_1", "a": None}
                )
            for bad_name in ("", "x" * 501):
                with pytest.raises(IntegrityError) as raised:
                    async with engine.begin() as connection:
                        await connection.execute(
                            text(album_insert),
                            {"i": uuid.uuid4(), "u": user_id, "b": "MPREb_2", "a": bad_name},
                        )
                assert "ck_saved_external_album_artist_name" in str(raised.value)

            # Hasta la 0039 la app no tenia INSERT en album/album_track (guardar un album
            # externo no escribia el catalogo); la 0040 lo concede para el importador
            # (D-257) y lo cubre test_0040_*.

            # Borrar al usuario arrastra sus guardados (D-24).
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                for table in _EXTERNAL_TABLES_0029:
                    assert await connection.scalar(text(f"SELECT count(*) FROM {table}")) == 0

            await downgrade_to("0028_listen_liked_songs_context")
            for table in _EXTERNAL_TABLES_0029:
                assert not await _table_exists(test_db_env, table)
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
    finally:
        await engine.dispose()


async def _as_worker(settings: Settings, statement: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.worker_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(statement), params or {})
    finally:
        await engine.dispose()


async def _assert_worker_permission_denied(settings: Settings, statement: str, params=None) -> None:
    with pytest.raises(Exception) as raised:
        await _as_worker(settings, statement, params)
    assert "permission denied" in str(raised.value)


async def test_0030_identidad_de_artista_pk_checks_unico_parcial_grants_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0029_external_library")
    for table in ("artist_provider_ref", "musicbrainz_lookup"):
        assert not await _table_exists(test_db_env, table)
    await apply_migrations()  # ejecuta el upgrade de 0030
    assert await _alembic_version(test_db_env) == code_head_revision()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    artist_id, other_artist = uuid.uuid4(), uuid.uuid4()
    try:
        async with engine.begin() as connection:
            for artist in (artist_id, other_artist):
                await connection.execute(
                    text(
                        "INSERT INTO artist (id, name, name_normalized, normalizer_version, "
                        "created_at) VALUES (:a, 't0030', 't0030', 1, now())"
                    ),
                    {"a": artist},
                )
        try:
            assert await _foreign_key_actions(engine, "artist_provider_ref") == {"artist_id": "c"}
            async with engine.begin() as connection:
                indexes = {
                    row.indexname: row.indexdef
                    for row in await connection.execute(
                        text(
                            "SELECT indexname, indexdef FROM pg_indexes "
                            "WHERE tablename IN ('artist_provider_ref', 'musicbrainz_lookup')"
                        )
                    )
                }
            assert "pk_artist_provider_ref" in indexes
            assert "pk_musicbrainz_lookup" in indexes
            assert "(artist_id)" in indexes["ix_artist_provider_ref_artist"]
            assert "WHERE (provider = 'musicbrainz'" in indexes["ux_artist_provider_ref_one_mbid"]
            assert "(status, next_attempt_at)" in indexes["ix_musicbrainz_lookup_status_next"]

            ref = (
                "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
                "VALUES (:a, :p, :e, :c)"
            )
            ok = {"a": artist_id, "p": "youtube_music", "e": "UCaaa", "c": "provider_declared"}
            async with engine.begin() as connection:
                await connection.execute(text(ref), ok)
                assert (
                    await connection.scalar(
                        text("SELECT first_seen_at IS NOT NULL FROM artist_provider_ref")
                    )
                    is True
                )
            # Un canal es de un solo artista; un artista puede tener varios canales.
            with pytest.raises(IntegrityError) as raised:
                async with engine.begin() as connection:
                    await connection.execute(text(ref), ok | {"a": other_artist})
            assert "pk_artist_provider_ref" in str(raised.value)
            async with engine.begin() as connection:
                await connection.execute(text(ref), ok | {"e": "UCbbb"})
            for bad in (
                {"p": "spotify"},
                {"e": ""},
                {"e": "x" * 65},
                {"c": "guess"},
            ):
                with pytest.raises(IntegrityError) as raised:
                    async with engine.begin() as connection:
                        await connection.execute(text(ref), ok | {"e": "UCzzz"} | bad)
                assert "ck_artist_provider_ref" in str(raised.value)

            # Como mucho un MBID por artista (indice unico parcial).
            mbid = ok | {"p": "musicbrainz", "e": str(uuid.uuid4()), "c": "musicbrainz_url"}
            async with engine.begin() as connection:
                await connection.execute(text(ref), mbid)
            with pytest.raises(IntegrityError) as raised:
                async with engine.begin() as connection:
                    await connection.execute(text(ref), mbid | {"e": str(uuid.uuid4())})
            assert "ux_artist_provider_ref_one_mbid" in str(raised.value)

            # Privilegios: SELECT e INSERT para la API y el worker; nadie UPDATE ni DELETE.
            await _as_app(test_db_env, "SELECT 1 FROM artist_provider_ref LIMIT 1")
            await _as_worker(test_db_env, "SELECT 1 FROM artist_provider_ref LIMIT 1")
            await _as_app(test_db_env, ref, ok | {"e": "UCccc"})
            await _as_worker(test_db_env, ref, ok | {"e": "UCddd"})
            for run in (_assert_permission_denied, _assert_worker_permission_denied):
                await run(test_db_env, "UPDATE artist_provider_ref SET confidence = 'matched_manual'")
                await run(test_db_env, "DELETE FROM artist_provider_ref")
            await _assert_permission_denied(
                test_db_env, "UPDATE artist SET name = 'z' WHERE id = :a", {"a": artist_id}
            )

            # musicbrainz_lookup: CHECK de estado, valores por defecto, privilegios por rol.
            enqueue = "INSERT INTO musicbrainz_lookup (channel_id, status) VALUES (:c, :s)"
            async with engine.begin() as connection:
                await connection.execute(text(enqueue), {"c": "UCq", "s": "pending"})
                row = (
                    await connection.execute(
                        text(
                            "SELECT attempts, mbid, checked_at, next_attempt_at IS NOT NULL AS due "
                            "FROM musicbrainz_lookup WHERE channel_id = 'UCq'"
                        )
                    )
                ).one()
            assert (row.attempts, row.mbid, row.checked_at, row.due) == (0, None, None, True)
            with pytest.raises(IntegrityError) as raised:
                async with engine.begin() as connection:
                    await connection.execute(text(enqueue), {"c": "UCr", "s": "weird"})
            assert "ck_musicbrainz_lookup_status" in str(raised.value)
            with pytest.raises(IntegrityError):  # channel_id es la clave
                async with engine.begin() as connection:
                    await connection.execute(text(enqueue), {"c": "UCq", "s": "pending"})
            await _as_app(test_db_env, enqueue + " ON CONFLICT DO NOTHING", {"c": "UCq", "s": "none"})
            await _as_app(test_db_env, "SELECT 1 FROM musicbrainz_lookup LIMIT 1")
            await _assert_permission_denied(
                test_db_env, "UPDATE musicbrainz_lookup SET status = 'none'"
            )
            await _assert_permission_denied(test_db_env, "DELETE FROM musicbrainz_lookup")
            await _as_worker(test_db_env, "SELECT 1 FROM musicbrainz_lookup LIMIT 1")
            await _as_worker(
                test_db_env,
                "UPDATE musicbrainz_lookup SET status = 'resolved', mbid = :m, attempts = 1, "
                "checked_at = now() WHERE channel_id = 'UCq'",
                {"m": uuid.uuid4()},
            )
            # Esta prueba mide head: desde la 0047 (ADR-0036 punto 15) el worker encola también,
            # porque materializar desde el generador crea la fila `pending`. Borrar sigue vedado.
            await _as_worker(test_db_env, enqueue, {"c": "UCw", "s": "pending"})
            await _assert_worker_permission_denied(test_db_env, "DELETE FROM musicbrainz_lookup")

            # Borrar el artista arrastra sus referencias (CASCADE).
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
                assert (
                    await connection.scalar(
                        text("SELECT count(*) FROM artist_provider_ref WHERE artist_id = :a"),
                        {"a": artist_id},
                    )
                    == 0
                )

            await downgrade_to("0029_external_library")
            for table in ("artist_provider_ref", "musicbrainz_lookup"):
                assert not await _table_exists(test_db_env, table)
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM musicbrainz_lookup"))
                await connection.execute(
                    text("DELETE FROM artist WHERE id = ANY(:a)"), {"a": [artist_id, other_artist]}
                )
    finally:
        await engine.dispose()


async def test_0031_external_album_coherencia_formato_y_downgrade_falla_con_escuchas_externas(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0030_artist_identity")
    await apply_migrations()  # ejecuta el upgrade de 0031
    assert await _alembic_version(test_db_env) == code_head_revision()
    user_id, artist_id, album_id = (uuid.uuid4() for _ in range(3))
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    insert_listen = (
        "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, "
        "played_ms, duration_ms, context_kind, context_album_id, context_genre, "
        "context_external_album_browse_id, context_external_album_title) "
        "VALUES (:id, :u, :c, :t, now(), 200000, 200000, :k, :al, :g, :b, :title)"
    )
    try:
        async with engine.begin() as connection:
            user_id, artist_id, track_id, album_id = await _seed_user_artist_track_album(
                connection, "t0031"
            )

        async def insert(kind: str, **context: object) -> None:
            params = {"al": None, "g": None, "b": None, "title": None} | context
            async with engine.begin() as connection:
                await connection.execute(
                    text(insert_listen),
                    {
                        "id": uuid.uuid4(),
                        "u": user_id,
                        "c": uuid.uuid4(),
                        "t": track_id,
                        "k": kind,
                        **params,
                    },
                )

        async def rejected_by(constraint: str, kind: str, **context: object) -> None:
            with pytest.raises(IntegrityError) as raised:
                await insert(kind, **context)
            assert constraint in str(raised.value)

        try:
            await insert("external_album", b="MPREb_abc123-_XY", title="Un album")
            # Falta el browse_id, el titulo, o sobra otro id de contexto.
            await rejected_by("ck_listen_context_coherence", "external_album", title="x")
            await rejected_by(
                "ck_listen_context_coherence", "external_album", b="MPREb_abc123"
            )
            await rejected_by(
                "ck_listen_context_coherence",
                "external_album",
                b="MPREb_abc123",
                title="x",
                al=album_id,
            )
            # Formato del browse_id y longitud del titulo.
            for bad in ("OLAK5uy_abc", "MPREb_", "MPREb_ab cd", "MPREb_" + "a" * 33):
                await rejected_by(
                    "ck_listen_context_external_album_browse_id",
                    "external_album",
                    b=bad,
                    title="x",
                )
            for bad_title in ("", "t" * 501):
                await rejected_by(
                    "ck_listen_context_external_album_title",
                    "external_album",
                    b="MPREb_abc123",
                    title=bad_title,
                )
            # Los demas contextos exigen las dos columnas nulas.
            await insert("album", al=album_id)
            await rejected_by("ck_listen_context_coherence", "album", al=album_id, b="MPREb_abc123")
            await rejected_by("ck_listen_context_coherence", "liked_songs", title="x")
            await insert("liked_songs")

            # El downgrade falla mientras haya escuchas `external_album` (docstring de 0031).
            with pytest.raises(Exception):
                await downgrade_to("0030_artist_identity")
            async with engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM listen WHERE context_kind = 'external_album' AND user_id = :u"),
                    {"u": user_id},
                )
            await downgrade_to("0030_artist_identity")
            with pytest.raises(Exception) as raised:
                await insert("liked_songs")  # las columnas ya no existen
            assert "context_external_album" in str(raised.value)
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
    finally:
        await engine.dispose()


async def test_0032_descargas_masivas_tablas_checks_unicos_parciales_grants_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0031_listen_external_album")
    for table in ("bulk_download_request", "bulk_download_item"):
        assert not await _table_exists(test_db_env, table)
    await apply_migrations()  # ejecuta el upgrade de 0032
    assert await _alembic_version(test_db_env) == code_head_revision()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            user_id, artist_id, track_id, album_id = await _seed_user_artist_track_album(
                connection, "t0032"
            )
        try:
            # FK: el lote cae con el usuario; los items con el lote y la pista; job y
            # expediente se ponen a NULL (`n`) si se purgan.
            assert await _foreign_key_actions(engine, "bulk_download_request") == {"user_id": "c"}
            assert await _foreign_key_actions(engine, "bulk_download_item") == {
                "bulk_id": "c",
                "track_id": "c",
                "job_id": "n",
                "resolution_id": "n",
            }
            async with engine.begin() as connection:
                indexes = {
                    row.indexname: row.indexdef
                    for row in await connection.execute(
                        text(
                            "SELECT indexname, indexdef FROM pg_indexes "
                            "WHERE tablename IN ('bulk_download_request', 'bulk_download_item')"
                        )
                    )
                }
            assert "WHERE (state = 'active'" in indexes["ux_bulk_download_request_one_active"]
            assert "WHERE (track_id IS NOT NULL)" in indexes["ux_bulk_download_item_track"]
            assert "WHERE (track_id IS NULL)" in indexes["ux_bulk_download_item_external"]
            assert "(state, next_attempt_at)" in indexes["ix_bulk_download_item_drain"]
            assert "(job_id)" in indexes["ix_bulk_download_item_job"]

            insert_request = (
                "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, "
                "state, item_count) VALUES (:id, :u, :k, :r, :s, :n)"
            )
            ok_request = {
                "u": user_id,
                "k": "external_album",
                "r": "ytmusic:MPREb_abc",
                "s": "active",
                "n": 3,
            }

            async def new_request(**override: object) -> uuid.UUID:
                request_id = uuid.uuid4()
                async with engine.begin() as connection:
                    await connection.execute(
                        text(insert_request), ok_request | {"id": request_id} | override
                    )
                return request_id

            async def request_rejected_by(constraint: str, **override: object) -> None:
                with pytest.raises(IntegrityError) as raised:
                    await new_request(**override)
                assert constraint in str(raised.value)

            bulk_id = await new_request()
            # D-217 / I12: un solo lote activo por (usuario, tipo, referencia).
            await request_rejected_by("ux_bulk_download_request_one_active")
            await new_request(k="liked", r="liked")  # otra lista
            await new_request(r="ytmusic:MPREb_otro")
            await new_request(s="finished")  # los terminados no cuentan...
            await new_request(s="cancelled")
            async with engine.begin() as connection:
                await connection.execute(
                    text("UPDATE bulk_download_request SET state = 'finished' WHERE id = :i"),
                    {"i": bulk_id},
                )
            await new_request()  # ...y cuando termina se puede crear uno nuevo
            await request_rejected_by("ck_bulk_download_request_source_kind", k="single", r="x1")
            await request_rejected_by("ck_bulk_download_request_state", s="weird", r="x2")
            await request_rejected_by("ck_bulk_download_request_item_count", n=-1, r="x3")
            await request_rejected_by("ck_bulk_download_request_source_ref", r="", k="liked")

            bulk_id = await new_request(r="ytmusic:MPREb_items")
            insert_item = (
                "INSERT INTO bulk_download_item (id, bulk_id, position, track_id, variant_key, "
                "external_video_id, state, deferred_reason, failure_class, attempts) "
                "VALUES (:id, :b, :p, :t, :v, :e, :s, :d, :f, :a)"
            )
            ok_item = {
                "b": bulk_id,
                "p": 0,
                "t": track_id,
                "v": "standard",
                "e": None,
                "s": "active",
                "d": None,
                "f": None,
                "a": 0,
            }

            async def new_item(**override: object) -> None:
                async with engine.begin() as connection:
                    await connection.execute(
                        text(insert_item), ok_item | {"id": uuid.uuid4()} | override
                    )

            async def item_rejected_by(constraint: str, **override: object) -> None:
                with pytest.raises(IntegrityError) as raised:
                    await new_item(**override)
                assert constraint in str(raised.value)

            await new_item()
            async with engine.begin() as connection:
                defaults = (
                    await connection.execute(
                        text(
                            "SELECT display_snapshot::text AS snap, "
                            "created_at IS NOT NULL AS stamped, next_attempt_at, job_id "
                            "FROM bulk_download_item WHERE bulk_id = :b"
                        ),
                        {"b": bulk_id},
                    )
                ).one()
            assert (defaults.snap, defaults.stamped) == ("{}", True)
            assert (defaults.next_attempt_at, defaults.job_id) == (None, None)
            # Misma pista y variante en el mismo lote: no; otra variante o posicion libre, si.
            await item_rejected_by("ux_bulk_download_item_track", p=1)
            await new_item(v="clean", p=1)
            # Item externo (sin pista): unico por (lote, external_video_id).
            external = {"t": None, "v": None, "e": "vid00000001", "s": "needs_pick"}
            await new_item(p=2, **external)
            await item_rejected_by("ux_bulk_download_item_external", p=3, **external)
            await new_item(p=3, **(external | {"e": "vid00000002"}))
            # Identidad: pista o video externo, al menos uno; con pista, variante.
            await item_rejected_by("ck_bulk_download_item_identity", t=None, v=None, e=None)
            await item_rejected_by("ck_bulk_download_item_variant_key", v=None, p=9)
            # Estado y motivo de aplazamiento van a la par.
            await item_rejected_by(
                "ck_bulk_download_item_deferred_reason", s="deferred", d=None, p=4
            )
            await item_rejected_by(
                "ck_bulk_download_item_deferred_reason", s="active", d="quota", p=5
            )
            await new_item(s="deferred", d="daily_cap", v="deferred-1", p=6)
            for bad in (
                {"s": "weird"},
                {"s": "deferred", "d": "mood"},
                {"f": "boom"},
                {"a": -1},
                {"p": -1},
            ):
                with pytest.raises(IntegrityError) as raised:
                    await new_item(v="bad-" + uuid.uuid4().hex[:6], **({"p": 7} | bad))
                assert "ck_bulk_download_item" in str(raised.value)
            await new_item(s="failed", f="permission_revoked", v="failed-1", p=8)

            # Privilegios: la aplicacion lee, escribe, actualiza y borra; el worker nada
            # (ADR-0003 frontera 7: el drenador vive en la API).
            for table in ("bulk_download_request", "bulk_download_item"):
                await _as_app(test_db_env, f"SELECT 1 FROM {table} LIMIT 1")
                await _assert_worker_permission_denied(
                    test_db_env, f"SELECT 1 FROM {table} LIMIT 1"
                )
            await _as_app(
                test_db_env,
                "UPDATE bulk_download_item SET attempts = attempts + 1 WHERE bulk_id = :b",
                {"b": bulk_id},
            )
            await _as_app(
                test_db_env,
                insert_item,
                ok_item | {"id": uuid.uuid4(), "v": "app-1", "p": 20},
            )
            await _as_app(test_db_env, insert_request, ok_request | {"id": uuid.uuid4(), "r": "app"})
            await _assert_worker_permission_denied(
                test_db_env, "DELETE FROM bulk_download_item WHERE bulk_id = :b", {"b": bulk_id}
            )
            await _as_app(
                test_db_env, "DELETE FROM bulk_download_item WHERE position = 20 AND bulk_id = :b",
                {"b": bulk_id},
            )

            # Borrar el usuario arrastra lotes e items (D-24).
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                for table in ("bulk_download_item", "bulk_download_request"):
                    assert await connection.scalar(text(f"SELECT count(*) FROM {table}")) == 0

            await downgrade_to("0031_listen_external_album")
            for table in ("bulk_download_request", "bulk_download_item"):
                assert not await _table_exists(test_db_env, table)
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
    finally:
        await engine.dispose()


# Sin digest: para insertar con la base bajada a una revisión anterior a 0055, donde las columnas
# del digest del sujeto no existen.
_INSERT_USER_BEFORE_0055_SQL = (
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
    "created_at, updated_at) VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now())"
)
# Con digest: para insertar con la base en head (0055 lo exige).
_INSERT_USER_SQL = (
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
    "created_at, updated_at, subject_digest, digest_key_version) "
    f"VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)


async def _owner_scalar(settings: Settings, statement: str, params: dict | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(text(statement), params or {})
    finally:
        await engine.dispose()


async def test_0033_contador_de_version_alta_relleno_permisos_funciones_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0032_bulk_download")
    assert not await _table_exists(test_db_env, "user_download_version")

    # Un usuario anterior a la migracion: lo cubre el relleno.
    old_user, app_user, owner_user = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(_INSERT_USER_BEFORE_0055_SQL), {"id": old_user, "n": "u33old"})
        try:
            await apply_migrations()  # ejecuta el upgrade de 0033
            assert await _alembic_version(test_db_env) == code_head_revision()

            count = "SELECT count(*) FROM user_download_version WHERE user_id = :u"
            assert await _owner_scalar(test_db_env, count, {"u": old_user}) == 1
            assert (
                await _owner_scalar(
                    test_db_env,
                    "SELECT version FROM user_download_version WHERE user_id = :u",
                    {"u": old_user},
                )
                == 0
            )

            # Alta como `melora_app` (bootstrap): la funcion del disparador es definer.
            await _as_app(test_db_env, _INSERT_USER_SQL, {"id": app_user, "n": "u33app"})
            assert await _owner_scalar(test_db_env, count, {"u": app_user}) == 1
            # Alta como propietario (`create_user`).
            async with engine.begin() as connection:
                await connection.execute(text(_INSERT_USER_SQL), {"id": owner_user, "n": "u33own"})
            assert await _owner_scalar(test_db_env, count, {"u": owner_user}) == 1

            # La app lee y borra, pero no inserta ni actualiza; el worker no toca nada.
            await _as_app(test_db_env, "SELECT 1 FROM user_download_version LIMIT 1")
            await _assert_permission_denied(
                test_db_env,
                "INSERT INTO user_download_version (user_id) VALUES (:u)",
                {"u": uuid.uuid4()},
            )
            await _assert_permission_denied(
                test_db_env, "UPDATE user_download_version SET version = version + 1"
            )
            await _assert_worker_permission_denied(
                test_db_env, "SELECT 1 FROM user_download_version LIMIT 1"
            )
            await _assert_worker_permission_denied(
                test_db_env, "DELETE FROM user_download_version"
            )
            await _as_app(
                test_db_env, "DELETE FROM user_download_version WHERE user_id = :u", {"u": app_user}
            )
            assert await _owner_scalar(test_db_env, count, {"u": app_user}) == 0

            # El ayudante no es invocable ni por la app ni por el worker.
            call = "SELECT public.melora_bump_download_version(:u)"
            await _assert_permission_denied(test_db_env, call, {"u": old_user})
            await _assert_worker_permission_denied(test_db_env, call, {"u": old_user})

            # Como propietario el ayudante sube una vez por transaccion (memo), no
            # hace nada si no hay fila, y avisa por el canal.
            async with engine.begin() as connection:
                for _ in range(2):
                    await connection.execute(
                        text("SELECT public.melora_bump_download_version(:u)"), {"u": old_user}
                    )
                await connection.execute(
                    text("SELECT public.melora_bump_download_version(:u)"), {"u": uuid.uuid4()}
                )
            assert (
                await _owner_scalar(
                    test_db_env,
                    "SELECT version FROM user_download_version WHERE user_id = :u",
                    {"u": old_user},
                )
                == 1
            )

            # El UPDATE de `job_requester` a `fulfilled` lo confirma `melora_app` (el
            # drenador vive en la API; `melora_worker` no tiene ningun privilegio sobre
            # esa tabla, 0016): el disparador definer sube el contador de ese usuario al
            # commit aunque la app no tenga UPDATE sobre `user_download_version`.
            async with engine.begin() as connection:
                _, job_artist, job_track, job_album = await _seed_user_artist_track_album(
                    connection, "t0033"
                )
                job_id = uuid.uuid4()
                await connection.execute(
                    text(
                        "INSERT INTO acquisition_job (id, track_id, variant_key, state, "
                        "created_at, first_eligible_at) "
                        "VALUES (:j, :t, 'v1', 'queued', now(), now())"
                    ),
                    {"j": job_id, "t": job_track},
                )
                await connection.execute(
                    text(
                        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                        "VALUES (:i, :j, :u, 'explicit_download', 'active')"
                    ),
                    {"i": uuid.uuid4(), "j": job_id, "u": old_user},
                )
            before = await _owner_scalar(
                test_db_env,
                "SELECT version FROM user_download_version WHERE user_id = :u",
                {"u": old_user},
            )
            await _as_app(
                test_db_env,
                "UPDATE job_requester SET state = 'fulfilled', resolved_at = now() "
                "WHERE job_id = :j",
                {"j": job_id},
            )
            after = await _owner_scalar(
                test_db_env,
                "SELECT version FROM user_download_version WHERE user_id = :u",
                {"u": old_user},
            )
            assert after == before + 1
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM job_requester WHERE job_id = :j"), {"j": job_id})
                await connection.execute(text("DELETE FROM acquisition_job WHERE id = :j"), {"j": job_id})
                await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": job_album})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": job_artist}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": job_artist})

            # Funciones: propietario, definer y search_path fijo.
            rows = await _owner_functions(test_db_env)
            assert {
                "melora_dv_create_counter_row",
                "melora_bump_download_version",
                "melora_dv_job_requester_changed",
            } <= set(rows)
            for name, (owner, is_definer, config) in rows.items():
                assert owner == test_db_env.db_owner.user
                assert "search_path=pg_catalog, pg_temp" in config
                assert is_definer == (name != "melora_bump_download_version")
            assert "lock_timeout=5s" in rows["melora_bump_download_version"][2]

            await downgrade_to("0032_bulk_download")
            assert not await _table_exists(test_db_env, "user_download_version")
            assert await _owner_functions(test_db_env) == {}
            assert (
                await _owner_scalar(
                    test_db_env,
                    "SELECT count(*) FROM pg_trigger WHERE tgname IN "
                    "('trg_app_user_download_version', 'trg_job_requester_download_version')",
                )
                == 0
            )
        finally:
            await apply_migrations()
            async with engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM app_user WHERE id IN (:a, :b, :c)"),
                    {"a": old_user, "b": app_user, "c": owner_user},
                )
    finally:
        await engine.dispose()


async def _owner_functions(settings: Settings) -> dict[str, tuple[str, bool, list[str]]]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef, "
                    "coalesce(p.proconfig, ARRAY[]::text[]) FROM pg_proc p "
                    "WHERE p.pronamespace = 'public'::regnamespace "
                    "AND (p.proname LIKE 'melora\_dv\_%' OR p.proname = 'melora_bump_download_version')"
                )
            )
            return {row[0]: (row[1], row[2], list(row[3])) for row in result}
    finally:
        await engine.dispose()


_FUNCTIONS_0034 = {
    "melora_dv_acquisition_job_changed",
    "melora_dv_bulk_request_changed",
    "melora_dv_bulk_item_changed",
    "melora_dv_match_resolution_changed",
}
_TRIGGERS_0034 = (
    "trg_acquisition_job_insert_download_version",
    "trg_acquisition_job_update_download_version",
    "trg_bulk_request_download_version",
    "trg_bulk_item_download_version",
    "trg_match_resolution_download_version",
)
_COUNT_TRIGGERS_0034 = "SELECT count(*) FROM pg_trigger WHERE tgname IN ({names})".format(
    names=", ".join(f"'{name}'" for name in _TRIGGERS_0034)
)


async def _download_version(settings: Settings, user_id: uuid.UUID) -> int:
    return await _owner_scalar(
        settings,
        "SELECT version FROM user_download_version WHERE user_id = :u",
        {"u": user_id},
    )


async def test_0034_disparadores_de_version_worker_rutas_sin_efecto_funciones_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0033_user_download_version")
    assert await _owner_scalar(test_db_env, _COUNT_TRIGGERS_0034) == 0
    assert not _FUNCTIONS_0034 & set(await _owner_functions(test_db_env))
    await apply_migrations()  # ejecuta el upgrade de 0034
    assert await _alembic_version(test_db_env) == code_head_revision()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    job_id, bulk_id, item_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    user_paused, user_cancelled = uuid.uuid4(), uuid.uuid4()
    resolution_ids = [uuid.uuid4(), uuid.uuid4()]
    seeded = None
    try:
        async with engine.begin() as connection:
            seeded = await _seed_user_artist_track_album(connection, "t0034")
            user_active, artist_id, track_id, album_id = seeded
            for user_id, name in ((user_paused, "u34pau"), (user_cancelled, "u34can")):
                await connection.execute(text(_INSERT_USER_SQL), {"id": user_id, "n": name})
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state, "
                    "created_at, first_eligible_at) "
                    "VALUES (:j, :t, 'v1', 'queued', now(), now())"
                ),
                {"j": job_id, "t": track_id},
            )
            for user_id, state in (
                (user_active, "active"),
                (user_paused, "paused"),
                (user_cancelled, "cancelled"),
            ):
                await connection.execute(
                    text(
                        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                        "VALUES (:i, :j, :u, 'explicit_download', :s)"
                    ),
                    {"i": uuid.uuid4(), "j": job_id, "u": user_id, "s": state},
                )

        async def versions() -> tuple[int, int, int]:
            return (
                await _download_version(test_db_env, user_active),
                await _download_version(test_db_env, user_paused),
                await _download_version(test_db_env, user_cancelled),
            )

        start = await versions()

        # Lo critico: el worker confirma el cambio de estado y el disparador definer
        # sube al solicitante `active` aunque el worker no tenga privilegios sobre
        # `job_requester` ni sobre el contador. `paused` y `cancelled` no se mueven.
        await _as_worker(
            test_db_env,
            "UPDATE acquisition_job SET state = 'downloading', phase = 'fetching' WHERE id = :j",
            {"j": job_id},
        )
        after_state = await versions()
        assert after_state == (start[0] + 1, start[1], start[2])

        # Latido del lease y progreso: no es un cambio de lo que ve el usuario.
        await _as_worker(
            test_db_env,
            "UPDATE acquisition_job SET bytes_done = 10, "
            "bytes_total = 100, progress_updated_at = now() WHERE id = :j",
            {"j": job_id},
        )
        assert await versions() == after_state

        # Estado terminal: ahora tambien el solicitante `paused`; `cancelled` nunca.
        await _as_worker(
            test_db_env,
            "UPDATE acquisition_job SET state = 'cancelled', phase = NULL, "
            "terminal_at = now() WHERE id = :j",
            {"j": job_id},
        )
        assert await versions() == (after_state[0] + 1, after_state[1] + 1, after_state[2])

        # Lotes: un item nuevo sube a su dueno.
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, "
                    "state, item_count) VALUES (:b, :u, 'playlist', 'p34', 'active', 1)"
                ),
                {"b": bulk_id, "u": user_active},
            )
        before_item = await _download_version(test_db_env, user_active)
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO bulk_download_item (id, bulk_id, position, track_id, "
                    "variant_key, state) VALUES (:i, :b, 0, :t, 'v1', 'active')"
                ),
                {"i": item_id, "b": bulk_id, "t": track_id},
            )
        assert await _download_version(test_db_env, user_active) == before_item + 1

        # Item cuya solicitud ya no existe: borrar la solicitud arrastra al item y su
        # disparador no encuentra el dueno; confirma sin error y sube una sola vez.
        before_delete = await _download_version(test_db_env, user_active)
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM bulk_download_request WHERE id = :b"), {"b": bulk_id}
            )
        assert await _download_version(test_db_env, user_active) == before_delete + 1
        assert (
            await _owner_scalar(
                test_db_env,
                "SELECT count(*) FROM bulk_download_item WHERE id = :i",
                {"i": item_id},
            )
            == 0
        )

        # match_resolution: con dueno sube; sin dueno (nulo) no hace nada.
        insert_resolution = (
            "INSERT INTO match_resolution (id, target_title, target_artists, request_kind, "
            "requested_by_user_id, state) "
            "VALUES (:i, 't34', '[]'::jsonb, 'user_play', :u, 'needs_choice')"
        )
        before_resolution = await versions()
        async with engine.begin() as connection:
            await connection.execute(text(insert_resolution), {"i": resolution_ids[0], "u": None})
        assert await versions() == before_resolution
        async with engine.begin() as connection:
            await connection.execute(
                text(insert_resolution), {"i": resolution_ids[1], "u": user_active}
            )
        assert await versions() == (
            before_resolution[0] + 1,
            before_resolution[1],
            before_resolution[2],
        )

        # Funciones: propietario, definer y search_path fijo; el worker no las ejecuta.
        rows = await _owner_functions(test_db_env)
        assert _FUNCTIONS_0034 <= set(rows)
        for name in _FUNCTIONS_0034:
            owner, is_definer, config = rows[name]
            assert owner == test_db_env.db_owner.user
            assert is_definer
            assert "search_path=pg_catalog, pg_temp" in config
        for role in (test_db_env.db_worker.user, test_db_env.db_app.user):
            for name in _FUNCTIONS_0034:
                assert not await _owner_scalar(
                    test_db_env,
                    f"SELECT has_function_privilege('{role}', 'public.{name}()', 'EXECUTE')",
                )

        await downgrade_to("0033_user_download_version")
        assert not _FUNCTIONS_0034 & set(await _owner_functions(test_db_env))
        assert await _owner_scalar(test_db_env, _COUNT_TRIGGERS_0034) == 0
    finally:
        await apply_migrations()
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM match_resolution WHERE id IN (:a, :b)"),
                {"a": resolution_ids[0], "b": resolution_ids[1]},
            )
            await connection.execute(
                text("DELETE FROM app_user WHERE id IN (:a, :b)"),
                {"a": user_paused, "b": user_cancelled},
            )
            if seeded:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": seeded[0]})
                await connection.execute(text("DELETE FROM acquisition_job WHERE id = :j"), {"j": job_id})
                await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": seeded[3]})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": seeded[1]}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": seeded[1]})
        await engine.dispose()


async def test_0039_artwork_checks_unicos_fk_diferida_grants_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0038_scheduler_worker_grants")
    for table in ("artwork", "artwork_source"):
        assert not await _table_exists(test_db_env, table)
    await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    good_hash = "a" * 64
    insert = "INSERT INTO artwork (id, kind, content_hash) VALUES (:i, 'cover', :h)"
    try:
        # El CHECK del hash: no hexadecimal, mayúsculas y longitud errónea se rechazan.
        for bad_hash in ("z" * 64, "A" * 64, "a" * 63):
            with pytest.raises(IntegrityError, match="ck_artwork_content_hash_hex"):
                async with engine.begin() as connection:
                    await connection.execute(text(insert), {"i": uuid.uuid4(), "h": bad_hash})

        async with engine.begin() as connection:
            await connection.execute(text(insert), {"i": uuid.uuid4(), "h": good_hash})
            # Varias filas sin hash conviven (índice único parcial).
            for _ in range(2):
                await connection.execute(
                    text("INSERT INTO artwork (id, kind) VALUES (:i, 'artist')"),
                    {"i": uuid.uuid4()},
                )
        with pytest.raises(IntegrityError, match="ux_artwork_content_hash"):
            async with engine.begin() as connection:
                await connection.execute(text(insert), {"i": uuid.uuid4(), "h": good_hash})

        # Un alias no puede apuntarse a sí mismo.
        own = uuid.uuid4()
        with pytest.raises(IntegrityError, match="ck_artwork_not_self_alias"):
            async with engine.begin() as connection:
                await connection.execute(
                    text("INSERT INTO artwork (id, kind, merged_into_id) VALUES (:i, 'cover', :i)"),
                    {"i": own},
                )

        # FK diferida: la fuente puede ir antes que su artwork dentro de la transacción,
        # pero no puede quedar huérfana al confirmar.
        artwork_id = uuid.uuid4()
        source = (
            "INSERT INTO artwork_source (id, artwork_id, provider, source_url_canonical, "
            "url_normalizer_version, ingest_profile_version) "
            "VALUES (:s, :a, 'youtube_music', :u, 1, 1)"
        )
        async with engine.begin() as connection:
            await connection.execute(
                text(source), {"s": uuid.uuid4(), "a": artwork_id, "u": "https://yt3/x"}
            )
            await connection.execute(
                text("INSERT INTO artwork (id, kind) VALUES (:i, 'cover')"), {"i": artwork_id}
            )
        with pytest.raises(IntegrityError, match="fk_artwork_source_artwork"):
            async with engine.begin() as connection:
                await connection.execute(
                    text(source), {"s": uuid.uuid4(), "a": uuid.uuid4(), "u": "https://yt3/y"}
                )
        with pytest.raises(IntegrityError, match="ux_artwork_source_url"):
            async with engine.begin() as connection:
                await connection.execute(
                    text(source), {"s": uuid.uuid4(), "a": artwork_id, "u": "https://yt3/x"}
                )

        # Permisos en head: la app lee, inserta y actualiza pero no borra. El worker inserta, desde
        # la 0047 (ADR-0036 punto 15: el generador materializa pistas, y con ellas carátulas, desde
        # el worker), pero tampoco borra. Esta prueba mide head, no la revisión 0039.
        app, worker = test_db_env.db_app.user, test_db_env.db_worker.user
        for table in ("artwork", "artwork_source"):
            for privilege, expected in (
                ("SELECT", True),
                ("INSERT", True),
                ("UPDATE", True),
                ("DELETE", False),
            ):
                assert (
                    await _owner_scalar(
                        test_db_env, f"SELECT has_table_privilege('{app}', 'public.{table}', '{privilege}')"
                    )
                    is expected
                )
            for privilege, expected in (
                ("SELECT", False),  # sólo por columnas (auditoría F4)
                ("INSERT", True),
                ("UPDATE", False),
                ("DELETE", False),
            ):
                assert (
                    await _owner_scalar(
                        test_db_env,
                        f"SELECT has_table_privilege('{worker}', 'public.{table}', '{privilege}')",
                    )
                    is expected
                )

        # Las referencias existen y son ON DELETE RESTRICT. La quinta,
        # `saved_external_album`, desaparece en la 0041 (cubierta en test_0041_*).
        for table in (
            "artist",
            "album",
            "track",
            "followed_external_artist",
        ):
            assert (await _foreign_key_actions(engine, table))["artwork_id"] == "r"
            # La app puede actualizar artwork_id y ninguna otra columna.
            columns = await _owner_scalar(
                test_db_env,
                "SELECT string_agg(attname, ',') FROM pg_attribute "
                f"WHERE attrelid = 'public.{table}'::regclass AND attnum > 0 AND NOT attisdropped "
                f"AND has_column_privilege('{app}', 'public.{table}', attname, 'UPDATE')",
            )
            expected = {"artwork_id"}
            if table == "album":
                # 0040 concede además las columnas del importador de álbumes.
                expected |= {
                    "title",
                    "title_normalized",
                    "release_year",
                    "total_tracks",
                    "primary_artist_id",
                }
            assert set(columns.split(",")) == expected, table

        await downgrade_to("0038_scheduler_worker_grants")
        for table in ("artwork", "artwork_source"):
            assert not await _table_exists(test_db_env, table)
    finally:
        await apply_migrations()
        await engine.dispose()


async def _updatable_columns(settings: Settings, table: str) -> set[str]:
    app = settings.db_app.user
    joined = await _owner_scalar(
        settings,
        "SELECT string_agg(attname, ',') FROM pg_attribute "
        f"WHERE attrelid = 'public.{table}'::regclass AND attnum > 0 AND NOT attisdropped "
        f"AND has_column_privilege('{app}', 'public.{table}', attname, 'UPDATE')",
    )
    return set(joined.split(",")) if joined else set()


async def test_0040_album_provider_ref_checks_unico_grants_y_downgrade(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    await downgrade_to("0039_artwork")
    assert not await _table_exists(test_db_env, "album_provider_ref")
    for table, column in (
        ("album", "release_year"),
        ("album_track", "upstream_missing_since"),
        ("album_track", "provider_video_id"),
    ):
        assert not await _owner_scalar(
            test_db_env,
            "SELECT count(*) > 0 FROM information_schema.columns "
            f"WHERE table_name = '{table}' AND column_name = '{column}'",
        )
    await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    artist_id, album_id, other_album_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    insert_ref = (
        "INSERT INTO album_provider_ref (provider, external_id, album_id) VALUES (:p, :e, :a)"
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:a, 't0040', 't0040', 1, now())"
                ),
                {"a": artist_id},
            )
            for identifier in (album_id, other_album_id):
                await connection.execute(
                    text(
                        "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
                        "release_type, edition, normalizer_version, created_at) "
                        "VALUES (:i, 't0040', 't0040', :a, 'album', 'standard', 1, now())"
                    ),
                    {"i": identifier, "a": artist_id},
                )

        for bad_year in (999, 10000):
            with pytest.raises(IntegrityError, match="ck_album_release_year"):
                async with engine.begin() as connection:
                    await connection.execute(
                        text("UPDATE album SET release_year = :y WHERE id = :i"),
                        {"y": bad_year, "i": album_id},
                    )
        with pytest.raises(IntegrityError, match="ck_album_provider_ref_provider"):
            async with engine.begin() as connection:
                await connection.execute(
                    text(insert_ref), {"p": "spotify", "e": "MPREb_abc", "a": album_id}
                )
        for bad_id in ("MPREb_", "MPREb_" + "a" * 33, "MPREb_a b", "OLAK5uy_abc"):
            with pytest.raises(IntegrityError, match="ck_album_provider_ref_external_id"):
                async with engine.begin() as connection:
                    await connection.execute(
                        text(insert_ref), {"p": "youtube_music", "e": bad_id, "a": album_id}
                    )

        params = {"p": "youtube_music", "e": "MPREb_abc-_1", "a": album_id}
        async with engine.begin() as connection:
            await connection.execute(text(insert_ref), params)
        with pytest.raises(IntegrityError, match="pk_album_provider_ref"):
            async with engine.begin() as connection:
                await connection.execute(text(insert_ref), {**params, "a": other_album_id})
        with pytest.raises(IntegrityError, match="ux_album_provider_ref_album"):
            async with engine.begin() as connection:
                await connection.execute(text(insert_ref), {**params, "e": "MPREb_other"})

        # La app inserta y actualiza sólo las columnas listadas, y nunca borra.
        app = test_db_env.db_app.user
        for table, inserts in (
            ("album_provider_ref", True),
            ("album", True),
            ("album_track", True),
        ):
            for privilege, expected in (
                ("SELECT", True),
                ("INSERT", inserts),
                ("DELETE", False),
            ):
                assert (
                    await _owner_scalar(
                        test_db_env,
                        f"SELECT has_table_privilege('{app}', 'public.{table}', '{privilege}')",
                    )
                    is expected
                ), (table, privilege)
        assert await _updatable_columns(test_db_env, "album_provider_ref") == {
            "fetched_at",
            "refresh_claimed_until",
            "upstream_suspect_since",
        }
        assert await _updatable_columns(test_db_env, "album") == {
            "title",
            "title_normalized",
            "release_year",
            "total_tracks",
            "primary_artist_id",
            "artwork_id",  # 0039
        }
        assert await _updatable_columns(test_db_env, "album_track") == {
            "track_no",
            "upstream_missing_since",
        }

        # Lo efectivo, con el rol de la aplicación.
        await _as_app(
            test_db_env,
            "UPDATE album_provider_ref SET fetched_at = now() WHERE album_id = :a",
            {"a": album_id},
        )
        await _as_app(
            test_db_env,
            "UPDATE album SET release_year = 1999 WHERE id = :a",
            {"a": album_id},
        )
        await _assert_permission_denied(
            test_db_env, "UPDATE album_provider_ref SET album_id = :a", {"a": album_id}
        )
        await _assert_permission_denied(
            test_db_env, "UPDATE album SET release_type = 'ep' WHERE id = :a", {"a": album_id}
        )
        await _assert_permission_denied(
            test_db_env, "UPDATE album_track SET track_id = :a", {"a": album_id}
        )
        await _assert_permission_denied(
            test_db_env, "UPDATE album_track SET provider_video_id = 'x'"
        )
        await _assert_permission_denied(
            test_db_env, "UPDATE album_provider_ref SET last_failure_refresh_at = now()"
        )
        legacy_insert = (
            "INSERT INTO saved_external_album (id, user_id, provider, browse_id, title) "
            "VALUES (:i, :u, 'youtube_music', 'MPREb_leg', 't')"
        )
        legacy_params = {"i": uuid.uuid4(), "u": uuid.uuid4()}
        # En head `saved_external_album` ya no existe (0041); la retirada de INSERT y la
        # conservación de SELECT/DELETE de la 0040 se comprueban en test_0041_* (c).
        assert not await _table_exists(test_db_env, "saved_external_album")
        for table in ("album_provider_ref", "album", "album_track"):
            await _assert_permission_denied(test_db_env, f"DELETE FROM {table}")

        # El borrado del álbum arrastra su identidad de proveedor.
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})
        assert (
            await _owner_scalar(
                test_db_env,
                "SELECT count(*) FROM album_provider_ref WHERE external_id = 'MPREb_abc-_1'",
            )
            == 0
        )

        await downgrade_to("0039_artwork")
        assert not await _table_exists(test_db_env, "album_provider_ref")
        assert not await _owner_scalar(
            test_db_env,
            "SELECT count(*) > 0 FROM information_schema.columns "
            "WHERE table_name = 'album' AND column_name = 'release_year'",
        )
        assert await _updatable_columns(test_db_env, "album") == {"artwork_id"}
        # Downgrade a la 0039: la app vuelve a poder insertar en saved_external_album. El
        # usuario no existe, asi que el permiso se prueba por la FK, no por "permission denied".
        with pytest.raises(Exception) as raised:
            await _as_app(test_db_env, legacy_insert, legacy_params)
        assert "permission denied" not in str(raised.value)
        await _assert_permission_denied(
            test_db_env,
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
            "VALUES (:a, :a, 1, 1)",
            {"a": uuid.uuid4()},
        )
    finally:
        await apply_migrations()
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM album WHERE id IN (:a, :b)"), {"a": album_id, "b": other_album_id}
            )
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
        await engine.dispose()


_SAVED_ALBUM_INSERT_0041 = (
    "INSERT INTO saved_external_album (id, user_id, provider, browse_id, title) "
    "VALUES (:i, :u, 'youtube_music', 'MPREb_0041', 'T')"
)


async def test_0041_vacia_la_tabla_antigua_la_elimina(test_db_env: Settings) -> None:
    await apply_migrations()
    await downgrade_to("0040_album_provider_ref")
    assert await _table_exists(test_db_env, "saved_external_album")
    try:
        await apply_migrations()
        assert not await _table_exists(test_db_env, "saved_external_album")
        assert await _alembic_version(test_db_env) == code_head_revision()
    finally:
        await apply_migrations()


async def test_0041_con_filas_antiguas_aborta_sin_cambiar_nada(test_db_env: Settings) -> None:
    await apply_migrations()
    await downgrade_to("0040_album_provider_ref")
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    user_id = None
    try:
        async with engine.begin() as connection:
            user_id, artist_id, _track_id, album_id = await _seed_user_artist_track_album(
                connection, "t0041b"
            )
            await connection.execute(
                text(_SAVED_ALBUM_INSERT_0041), {"i": uuid.uuid4(), "u": user_id}
            )
        with pytest.raises(Exception, match="quedan 1 guardados antiguos sin convertir"):
            await apply_migrations()
        assert await _table_exists(test_db_env, "saved_external_album")
        assert await _alembic_version(test_db_env) == "0040_album_provider_ref"
        assert (
            await _owner_scalar(test_db_env, "SELECT count(*) FROM saved_external_album") == 1
        )
    finally:
        if user_id is not None:
            async with engine.begin() as connection:
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
                await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})
                await connection.execute(
                    text("DELETE FROM track WHERE primary_artist_id = :a"), {"a": artist_id}
                )
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist_id})
        await apply_migrations()
        await engine.dispose()


async def test_0041_downgrade_recrea_la_tabla_como_en_la_0040(test_db_env: Settings) -> None:
    await apply_migrations()
    assert not await _table_exists(test_db_env, "saved_external_album")
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        await downgrade_to("0040_album_provider_ref")
        assert await _table_exists(test_db_env, "saved_external_album")

        async with engine.begin() as connection:
            rows = await connection.execute(
                text(
                    "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                    "WHERE table_name = 'saved_external_album'"
                )
            )
            columns = {row.column_name: (row.data_type, row.is_nullable) for row in rows}
            constraints = {
                row.conname
                for row in await connection.execute(
                    text(
                        "SELECT conname FROM pg_constraint "
                        "WHERE conrelid = 'public.saved_external_album'::regclass"
                    )
                )
            }
            indexes = {
                row.indexname: row.indexdef
                for row in await connection.execute(
                    text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = :t"),
                    {"t": "saved_external_album"},
                )
            }
        assert columns == {
            "id": ("uuid", "NO"),
            "user_id": ("uuid", "NO"),
            "provider": ("text", "NO"),
            "browse_id": ("text", "NO"),
            "title": ("text", "NO"),
            "artist_name": ("text", "YES"),
            "saved_at": ("timestamp with time zone", "NO"),
            "artwork_id": ("uuid", "YES"),
        }
        assert {
            "pk_saved_external_album",
            "ux_saved_external_album_id",
            "ck_saved_external_album_provider",
            "ck_saved_external_album_browse_id",
            "ck_saved_external_album_title",
            "ck_saved_external_album_artist_name",
            "fk_saved_external_album_artwork",
        } <= constraints
        assert "(user_id, saved_at DESC, id DESC)" in indexes["ix_saved_external_album_user_saved"]
        assert await _foreign_key_actions(engine, "saved_external_album") == {
            "user_id": "c",
            "artwork_id": "r",
        }

        app = test_db_env.db_app.user
        for privilege, expected in (
            ("SELECT", True),
            ("DELETE", True),
            ("INSERT", False),
            ("UPDATE", False),  # sólo por columna
        ):
            assert (
                await _owner_scalar(
                    test_db_env,
                    f"SELECT has_table_privilege('{app}', 'public.saved_external_album', "
                    f"'{privilege}')",
                )
                is expected
            ), privilege
        assert await _updatable_columns(test_db_env, "saved_external_album") == {"artwork_id"}
        await _assert_permission_denied(
            test_db_env, _SAVED_ALBUM_INSERT_0041, {"i": uuid.uuid4(), "u": uuid.uuid4()}
        )
        await _as_app(test_db_env, "DELETE FROM saved_external_album")
    finally:
        await apply_migrations()
        await engine.dispose()
