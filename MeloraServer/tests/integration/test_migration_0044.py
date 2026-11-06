"""Migración 0044 (M21 S3, ADR-0033 punto 4 + DM-3): `lastfm_link` y `lastfm_link_pending`.

Todas las pruebas dejan la base en `head` al terminar, con o sin fallo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.keyring_check import read_key_versions_in_use
from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM
from tests.integration.test_migrations import _alembic_version, _table_exists

PREVIOUS = "0043_match_resolution_grants"
#: Versiones que ninguna otra tabla de la base de pruebas usa.
UNUSED_VERSION = 7


async def _new_user(connection) -> uuid.UUID:
    user_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
            "created_at, updated_at, subject_digest, digest_key_version) "
            f"VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
        ),
        {"id": user_id, "n": f"u0044{user_id.hex[:8]}"},
    )
    return user_id


async def _insert_link(connection, user_id, username="Rj", key=None, version=1, status="linked"):
    await connection.execute(
        text(
            "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
            "session_key_ciphertext, session_key_key_version, status) "
            "VALUES (:u, :name, :key, :sk, :v, :s)"
        ),
        {
            "u": user_id,
            "name": username,
            "key": username.lower() if key is None else key,
            "sk": b"\x01cipher",
            "v": version,
            "s": status,
        },
    )


async def _insert_pending(connection, user_id, **overrides) -> None:
    values = {
        "u": user_id,
        "hash": uuid.uuid4().bytes,
        "cipher": b"\x01token",
        "v": 1,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=60),
        "outcome": None,
        "finished": None,
        **overrides,
    }
    await connection.execute(
        text(
            "INSERT INTO lastfm_link_pending (user_id, token_hash, token_ciphertext, "
            "token_key_version, expires_at, outcome, finished_at) "
            "VALUES (:u, :hash, :cipher, :v, :exp, :outcome, :finished)"
        ),
        values,
    )


async def _insert_terminal(connection, user_id, outcome="expired") -> None:
    await _insert_pending(
        connection,
        user_id,
        hash=None,
        cipher=None,
        v=None,
        outcome=outcome,
        finished=datetime.now(timezone.utc),
    )


async def _cleanup(engine, *user_ids) -> None:
    async with engine.begin() as connection:
        for user_id in user_ids:
            await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})


async def test_0044_unicidad_checks_cascada_y_downgrade(test_db_env: Settings) -> None:
    await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
    assert await _table_exists(test_db_env, "lastfm_link")
    assert await _table_exists(test_db_env, "lastfm_link_pending")

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        first = await _new_user(connection)
        second = await _new_user(connection)
    try:
        async with engine.begin() as connection:
            await _insert_link(connection, first, username="RJ_Fan")

        # Una cuenta de Last.fm por servidor: la clave normalizada es única, aunque
        # el nombre llegue con otras mayúsculas.
        with pytest.raises(IntegrityError, match="uq_lastfm_link_username_key"):
            async with engine.begin() as connection:
                await _insert_link(connection, second, username="rj_fan")
        # La clave tiene que ser `lower(nombre)`.
        with pytest.raises(IntegrityError, match="ck_lastfm_link_username_key_normalized"):
            async with engine.begin() as connection:
                await _insert_link(connection, second, username="Otro", key="Otro")
        with pytest.raises(IntegrityError, match="ck_lastfm_link_status"):
            async with engine.begin() as connection:
                await _insert_link(connection, second, username="otro", status="revoked")
        with pytest.raises(IntegrityError, match="ck_lastfm_link_session_key_version"):
            async with engine.begin() as connection:
                await _insert_link(connection, second, username="otro", version=0)

        # Pendiente vivo: token completo y sin outcome. Uno por usuario.
        async with engine.begin() as connection:
            await _insert_pending(connection, first)
        with pytest.raises(IntegrityError, match="lastfm_link_pending_pkey"):
            async with engine.begin() as connection:
                await _insert_pending(connection, first)
        # `token_hash` único.
        with pytest.raises(IntegrityError, match="uq_lastfm_link_pending_token_hash"):
            async with engine.begin() as connection:
                same_hash = (
                    await connection.execute(
                        text("SELECT token_hash FROM lastfm_link_pending WHERE user_id = :u"),
                        {"u": first},
                    )
                ).scalar_one()
                await _insert_pending(connection, second, hash=same_hash)

        # DM-3: un vivo sin token, o un terminal con token, se rechaza.
        with pytest.raises(IntegrityError, match="ck_lastfm_link_pending_outcome_matches_token"):
            async with engine.begin() as connection:
                await _insert_pending(connection, second, hash=None, cipher=None, v=None)
        with pytest.raises(IntegrityError, match="ck_lastfm_link_pending_outcome_matches_token"):
            async with engine.begin() as connection:
                await _insert_pending(
                    connection, second, outcome="expired", finished=datetime.now(timezone.utc)
                )
        # Token a medias, aunque haya outcome: todo o nada.
        with pytest.raises(IntegrityError, match="ck_lastfm_link_pending_token_all_or_none"):
            async with engine.begin() as connection:
                await _insert_pending(
                    connection,
                    second,
                    hash=None,
                    outcome="expired",
                    finished=datetime.now(timezone.utc),
                )
        # Outcome fuera de la lista, y `finished_at` sólo con outcome.
        with pytest.raises(IntegrityError, match="ck_lastfm_link_pending_outcome\\b"):
            async with engine.begin() as connection:
                await _insert_terminal(connection, second, outcome="nope")
        with pytest.raises(
            IntegrityError, match="ck_lastfm_link_pending_finished_matches_outcome"
        ):
            async with engine.begin() as connection:
                await _insert_pending(connection, second, finished=datetime.now(timezone.utc))
        # Un terminal válido: sin token, con outcome y finished_at.
        async with engine.begin() as connection:
            await _insert_terminal(connection, second, outcome="already_linked_elsewhere")

        # Borrar al usuario borra sus filas (y sólo las suyas).
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": first})
            remaining = (
                await connection.execute(
                    text(
                        "SELECT user_id FROM lastfm_link_pending "
                        "UNION ALL SELECT user_id FROM lastfm_link"
                    )
                )
            ).scalars().all()
        assert remaining == [second]

        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        assert not await _table_exists(test_db_env, "lastfm_link")
        assert not await _table_exists(test_db_env, "lastfm_link_pending")
    finally:
        await apply_migrations()
        await _cleanup(engine, first, second)
        await engine.dispose()
    assert await _alembic_version(test_db_env) == code_head_revision()


async def test_read_key_versions_in_use_incluye_las_tablas_de_lastfm(
    test_db_env: Settings,
) -> None:
    """Una versión usada sólo por una `sk` o un token pendiente cuenta como «en uso».

    Sin esto, un backup restaurado sin llavero generaría una clave nueva en silencio y
    dejaría indescifrables los vínculos (ADR-0033 punto 3, D-91).
    """
    await apply_migrations()
    url = test_db_env.owner_database_url
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        link_user = await _new_user(connection)
        pending_user = await _new_user(connection)
    try:
        before = await read_key_versions_in_use(url)
        assert UNUSED_VERSION not in before
        assert UNUSED_VERSION + 1 not in before

        async with engine.begin() as connection:
            await _insert_link(connection, link_user, username="v7", version=UNUSED_VERSION)
        assert UNUSED_VERSION in await read_key_versions_in_use(url)

        async with engine.begin() as connection:
            await _insert_pending(connection, pending_user, v=UNUSED_VERSION + 1)
        assert UNUSED_VERSION + 1 in await read_key_versions_in_use(url)

        # Un terminal (token a NULL) no aporta un NULL ni su versión antigua.
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM lastfm_link_pending WHERE user_id = :u"), {"u": pending_user}
            )
            await _insert_terminal(connection, pending_user)
        versions = await read_key_versions_in_use(url)
        assert None not in versions
        assert UNUSED_VERSION + 1 not in versions
    finally:
        await _cleanup(engine, link_user, pending_user)
        await engine.dispose()
