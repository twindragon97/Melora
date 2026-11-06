"""Migración 0045 (M22 S3, ADR-0034): outbox, cola de loves, instancia y GRANT por columna.

Todas las pruebas dejan la base en `head` al terminar, con o sin fallo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM
from tests.integration.seed_playback import insertar_pista
from tests.integration.test_migrations import _alembic_version, _table_exists

PREVIOUS = "0044_lastfm_link"
NEW_TABLES = ("scrobble_outbox", "lastfm_love_queue", "lastfm_love_sent", "lastfm_instance_state")


async def _new_user(connection) -> uuid.UUID:
    user_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
            "created_at, updated_at, subject_digest, digest_key_version) "
            f"VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
        ),
        {"id": user_id, "n": f"u0045{user_id.hex[:8]}"},
    )
    return user_id


async def _insert_outbox(connection, user_id, **overrides) -> uuid.UUID:
    values = {
        "id": uuid.uuid4(),
        "u": user_id,
        "listen": uuid.uuid4(),
        "artist": "Artist",
        "track": "Track",
        "album": None,
        "duration": None,
        "ts": datetime.now(timezone.utc),
        "state": "pending",
        "claimed": None,
        "resolved": None,
        "ignored": None,
        "drop": None,
        **overrides,
    }
    await connection.execute(
        text(
            "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, album, "
            "duration_s, timestamp_utc, state, claimed_at, resolved_at, ignored_code, "
            "drop_reason) VALUES (:id, :u, :listen, :artist, :track, :album, :duration, :ts, "
            ":state, :claimed, :resolved, :ignored, :drop)"
        ),
        values,
    )
    return values["listen"]


async def _insert_terminal(connection, user_id, state, **overrides) -> None:
    await _insert_outbox(
        connection,
        user_id,
        artist=None,
        track=None,
        state=state,
        resolved=datetime.now(timezone.utc),
        **overrides,
    )


async def test_0045_tablas_checks_cascada_y_downgrade(test_db_env: Settings) -> None:
    await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
    for table in NEW_TABLES:
        assert await _table_exists(test_db_env, table)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        user = await _new_user(connection)
        other = await _new_user(connection)
    seeded_track = None
    try:
        # La fila única de la instancia la siembra la migración.
        async with engine.begin() as connection:
            rows = (
                await connection.execute(text("SELECT id, consecutive_rate_limits FROM lastfm_instance_state"))
            ).all()
        assert [tuple(row) for row in rows] == [(1, 0)]
        with pytest.raises(IntegrityError, match="ck_lastfm_instance_state_single_row"):
            async with engine.begin() as connection:
                await connection.execute(text("INSERT INTO lastfm_instance_state (id) VALUES (2)"))
        with pytest.raises(IntegrityError, match="ck_lastfm_instance_state_stop_matches_reason"):
            async with engine.begin() as connection:
                await connection.execute(text("UPDATE lastfm_instance_state SET stopped_at = now()"))
        with pytest.raises(IntegrityError, match="ck_lastfm_instance_state_stop_reason"):
            async with engine.begin() as connection:
                await connection.execute(
                    text("UPDATE lastfm_instance_state SET stopped_at = now(), stop_reason = 'x'")
                )

        # Un vivo con nombres y un terminal sin ellos son válidos.
        async with engine.begin() as connection:
            listen = await _insert_outbox(connection, user)
            await _insert_terminal(connection, user, "accepted")
            await _insert_terminal(connection, user, "ignored", ignored=1)
            await _insert_terminal(connection, user, "dropped", drop="expired")
            await _insert_outbox(
                connection, user, state="sending", claimed=datetime.now(timezone.utc)
            )

        # `listen_id` único.
        with pytest.raises(IntegrityError, match="uq_scrobble_outbox_listen_id"):
            async with engine.begin() as connection:
                await _insert_outbox(connection, other, listen=listen)
        # `ignored_code` 5 es una confusión con el error 5 de Last.fm (DM-8).
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_ignored_code\\b"):
            async with engine.begin() as connection:
                await _insert_terminal(connection, other, "ignored", ignored=5)
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_ignored_code_matches_state"):
            async with engine.begin() as connection:
                await _insert_terminal(connection, other, "accepted", ignored=1)
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_(state|names_match_state)"):
            async with engine.begin() as connection:
                await _insert_outbox(connection, other, state="nope")
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_drop_reason\\b"):
            async with engine.begin() as connection:
                await _insert_terminal(connection, other, "dropped", drop="nope")
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_drop_reason_matches_state"):
            async with engine.begin() as connection:
                await _insert_terminal(connection, other, "accepted", drop="expired")
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_claimed_matches_state"):
            async with engine.begin() as connection:
                await _insert_outbox(connection, other, state="sending")
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_resolved_matches_state"):
            async with engine.begin() as connection:
                await _insert_outbox(connection, other, artist=None, track=None, state="accepted")
        # Un terminal no conserva nombres; un vivo no puede no tenerlos.
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_names_match_state"):
            async with engine.begin() as connection:
                await _insert_outbox(
                    connection, other, state="accepted", resolved=datetime.now(timezone.utc)
                )
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_names_match_state"):
            async with engine.begin() as connection:
                await _insert_outbox(connection, other, artist=None)
        with pytest.raises(IntegrityError, match="ck_scrobble_outbox_duration"):
            async with engine.begin() as connection:
                await _insert_outbox(connection, other, duration=0)

        # La cola de loves: `unlove` sin nombres, `love` con ellos.
        # Se siembra una pista propia: sin ella la comprobación se saltaba en silencio si
        # `melora_ci` estaba vacía (T-a de M22).
        async with engine.begin() as connection:
            track_id = await insertar_pista(connection)
        seeded_track = track_id
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_love_queue (user_id, track_id, action) "
                    "VALUES (:u, :t, 'unlove')"
                ),
                {"u": user, "t": track_id},
            )
        with pytest.raises(IntegrityError, match="ck_lastfm_love_queue_names_match_action"):
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "INSERT INTO lastfm_love_queue (user_id, track_id, action) "
                        "VALUES (:u, :t, 'love')"
                    ),
                    {"u": other, "t": track_id},
                )

        # Borrar al usuario borra sus filas, y sólo las suyas.
        async with engine.begin() as connection:
            await _insert_outbox(connection, other)
            await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user})
            remaining = (
                await connection.execute(text("SELECT DISTINCT user_id FROM scrobble_outbox"))
            ).scalars().all()
        assert remaining == [other]

        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        for table in NEW_TABLES:
            assert not await _table_exists(test_db_env, table)
    finally:
        await apply_migrations()
        async with engine.begin() as connection:
            for user_id in (user, other):
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
            if seeded_track is not None:
                artist = (
                    await connection.execute(
                        text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": seeded_track}
                    )
                ).scalar_one()
                await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": seeded_track})
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})
        await engine.dispose()
    assert await _alembic_version(test_db_env) == code_head_revision()


async def test_0045_grants_por_columna_y_por_tabla(test_db_env: Settings) -> None:
    await apply_migrations()
    app = test_db_env.db_app.user
    worker = test_db_env.db_worker.user
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:

            async def column(role: str, column_name: str, privilege: str) -> bool:
                return (
                    await connection.execute(
                        text(
                            "SELECT has_column_privilege(:r, 'lastfm_link', :c, :p)"
                        ),
                        {"r": role, "c": column_name, "p": privilege},
                    )
                ).scalar_one()

            async def table(role: str, table_name: str, privilege: str) -> bool:
                return (
                    await connection.execute(
                        text("SELECT has_table_privilege(:r, :t, :p)"),
                        {"r": role, "t": table_name, "p": privilege},
                    )
                ).scalar_one()

            # Worker: lee la `sk` y su versión, el nombre normalizado y `linked_at`...
            for name in (
                "session_key_ciphertext",
                "session_key_key_version",
                "lastfm_username_key",
                "linked_at",
                "user_id",
                "status",
            ):
                assert await column(worker, name, "SELECT"), name
            # ...y sólo actualiza el estado. (El nombre visible lo lee desde 0046.)
            assert await column(worker, "status", "UPDATE")
            assert await column(worker, "status_changed_at", "UPDATE")
            assert not await column(worker, "lastfm_username", "UPDATE")
            assert not await column(worker, "session_key_ciphertext", "UPDATE")
            assert not await column(worker, "linked_at", "UPDATE")
            # La app conserva todo en `lastfm_link`.
            assert await table(app, "lastfm_link", "UPDATE")

            for name in ("scrobble_outbox", "lastfm_love_queue"):
                for privilege in ("SELECT", "UPDATE", "DELETE"):
                    assert await table(worker, name, privilege), (name, privilege)
                    assert await table(app, name, privilege), (name, privilege)
                assert await table(app, name, "INSERT")
                assert not await table(worker, name, "INSERT")
            assert await table(worker, "lastfm_love_sent", "INSERT")
            assert await table(worker, "lastfm_love_sent", "DELETE")
            assert not await table(worker, "lastfm_love_sent", "UPDATE")
            assert await table(app, "lastfm_love_sent", "SELECT")
            assert await table(app, "lastfm_love_sent", "DELETE")
            # Desde la 0048 (M22b) la API inserta `lastfm_love_sent` (columna a columna para UPDATE).
            assert await table(app, "lastfm_love_sent", "INSERT")
            assert not await table(app, "lastfm_love_sent", "UPDATE")
            for role in (app, worker):
                assert await table(role, "lastfm_instance_state", "SELECT")
                assert await table(role, "lastfm_instance_state", "UPDATE")
                assert not await table(role, "lastfm_instance_state", "INSERT")
                assert not await table(role, "lastfm_instance_state", "DELETE")

            # Escuchas y likes los lee el worker desde 0046 (M23a); aquí sólo que no escribe.
            for name in ("listen", "track_like"):
                assert not await table(worker, name, "INSERT"), name
    finally:
        await engine.dispose()


async def test_0045_downgrade_revoca_los_grant_de_columna(test_db_env: Settings) -> None:
    await apply_migrations()
    worker = test_db_env.db_worker.user
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        await downgrade_to(PREVIOUS)
        async with engine.connect() as connection:
            rows = {
                (name, privilege): (
                    await connection.execute(
                        text("SELECT has_column_privilege(:r, 'lastfm_link', :c, :p)"),
                        {"r": worker, "c": name, "p": privilege},
                    )
                ).scalar_one()
                for name, privilege in (
                    ("session_key_ciphertext", "SELECT"),
                    ("linked_at", "SELECT"),
                    ("status", "UPDATE"),
                    ("user_id", "SELECT"),
                )
            }
        assert rows == {
            ("session_key_ciphertext", "SELECT"): False,
            ("linked_at", "SELECT"): False,
            ("status", "UPDATE"): False,
            ("user_id", "SELECT"): True,
        }
    finally:
        await apply_migrations()
        await engine.dispose()
    assert await _alembic_version(test_db_env) == code_head_revision()
