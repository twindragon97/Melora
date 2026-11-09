"""M21 T1: versiones de clave en uso, borrado de usuario y cifrado real contra la base.

Spec `docs/specifications/m21-lastfm-link.md` §5 fila T1.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.keyring_check import read_key_versions_in_use
from melora.data.migrate import apply_migrations
from melora.identity.user_deletion import delete_user
from melora.platform.config import Settings
from melora.platform.field_encryption import FieldRef, decrypt_field, encrypt_field
from melora.platform.keyring import Keyring, KeyPurpose
from tests.integration.test_migration_0044 import (
    _cleanup,
    _insert_link,
    _insert_pending,
    _new_user,
)
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

#: Versiones que ninguna otra prueba ni tabla usa.
LINK_VERSION = 21
PENDING_VERSION = 22
TOMBSTONE_VERSION = 23

SESSION_KEY = b"sk-en-claro-0123456789abcdef"
REQUEST_TOKEN = b"token-en-claro-fedcba9876543210"


def _keyring(version: int) -> Keyring:
    return Keyring(active_version=version, keys_by_version={version: os.urandom(32)})


async def test_read_key_versions_ve_cada_tabla_por_separado(test_db_env: Settings) -> None:
    """Cada tabla aporta sus versiones aunque la otra no tenga ninguna fila."""
    await apply_migrations()
    url = test_db_env.owner_database_url
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        link_user = await _new_user(connection)
        pending_user = await _new_user(connection)
    try:
        before = await read_key_versions_in_use(url)
        assert LINK_VERSION not in before
        assert PENDING_VERSION not in before

        # Sólo `lastfm_link`: no puede aparecer la versión de la otra tabla.
        async with engine.begin() as connection:
            await _insert_link(connection, link_user, username="t1link", version=LINK_VERSION)
        only_link = await read_key_versions_in_use(url)
        assert LINK_VERSION in only_link
        assert PENDING_VERSION not in only_link

        # Sólo `lastfm_link_pending`: ésta es la que mata la mutación de la unión.
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": link_user}
            )
            await _insert_pending(connection, pending_user, v=PENDING_VERSION)
        only_pending = await read_key_versions_in_use(url)
        assert PENDING_VERSION in only_pending
        assert LINK_VERSION not in only_pending
    finally:
        await _cleanup(engine, link_user, pending_user)
        await engine.dispose()


async def test_read_key_versions_ve_los_tombstones_ademas_de_las_dos_tablas(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    url = test_db_env.owner_database_url
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        survivor = await _new_user(connection)
        # El tombstone copia la versión del digest de la fila `app_user` (la función SQL
        # `delete_user_account`, nunca el llavero). Un trigger hace inmutable esa columna
        # (M24a N3), así que el victim nace ya con la versión única en vez de actualizarse.
        victim = uuid.uuid4()
        victim_name = f"t1del{victim.hex[:8]}"
        await connection.execute(
            text(
                "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
                "created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), "
                f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, :v)"
            ),
            {"id": victim, "n": victim_name, "v": TOMBSTONE_VERSION},
        )
    try:
        async with engine.begin() as connection:
            await _insert_link(connection, survivor, username="t1surv", version=LINK_VERSION)
        # El victim está en `app_user` con la 23: ya cuenta, pero por esa tabla.
        assert TOMBSTONE_VERSION in await read_key_versions_in_use(url)

        await delete_user(test_db_env, _keyring(1), victim_name)

        async with engine.connect() as connection:
            tombstone_versions = (
                await connection.execute(
                    text("SELECT digest_key_version FROM user_tombstone WHERE digest_key_version = :v"),
                    {"v": TOMBSTONE_VERSION},
                )
            ).scalars().all()
            gone = (
                await connection.execute(
                    text("SELECT count(*) FROM app_user WHERE id = :u"), {"u": victim}
                )
            ).scalar_one()
        assert gone == 0
        assert tombstone_versions == [TOMBSTONE_VERSION]

        # El espejo `user_deleted` del diario también copia la versión y, dejado ahí, taparía
        # la rama del tombstone (una mutación que la quitara seguiría en verde). Se retira para
        # que la versión sólo pueda venir de `user_tombstone`.
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "DELETE FROM security_journal_entry WHERE tombstone_id IN "
                    "(SELECT id FROM user_tombstone WHERE digest_key_version = :v)"
                ),
                {"v": TOMBSTONE_VERSION},
            )

        versions = await read_key_versions_in_use(url)
        assert TOMBSTONE_VERSION in versions
        assert LINK_VERSION in versions
    finally:
        async with engine.begin() as connection:
            # El borrado deja entradas de diario que apuntan al tombstone (FK).
            await connection.execute(
                text(
                    "DELETE FROM security_journal_entry WHERE tombstone_id IN "
                    "(SELECT id FROM user_tombstone WHERE digest_key_version = :v)"
                ),
                {"v": TOMBSTONE_VERSION},
            )
            await connection.execute(
                text("DELETE FROM user_tombstone WHERE digest_key_version = :v"),
                {"v": TOMBSTONE_VERSION},
            )
        await _cleanup(engine, survivor, victim)
        await engine.dispose()


async def test_delete_user_purga_las_filas_de_lastfm_de_ambas_tablas(
    test_db_env: Settings,
) -> None:
    await apply_migrations()
    url = test_db_env.owner_database_url
    engine = create_async_engine(url, poolclass=NullPool)
    suffix = uuid.uuid4().hex[:8]
    async with engine.begin() as connection:
        victim = await _new_user(connection)
        bystander = await _new_user(connection)
        await connection.execute(
            text("UPDATE app_user SET username = :n WHERE id = :u"),
            {"n": f"t1purge{suffix}", "u": victim},
        )
        await _insert_link(connection, victim, username=f"t1v{suffix}", version=LINK_VERSION)
        await _insert_pending(connection, victim, v=PENDING_VERSION)
        await _insert_link(connection, bystander, username=f"t1b{suffix}", version=LINK_VERSION)
        await _insert_pending(connection, bystander, v=PENDING_VERSION)
    try:
        await delete_user(test_db_env, _keyring(TOMBSTONE_VERSION), f"t1purge{suffix}")

        async with engine.connect() as connection:
            for table in ("lastfm_link", "lastfm_link_pending"):
                owners = (
                    await connection.execute(
                        text(f"SELECT user_id FROM {table} WHERE user_id IN (:a, :b)"),
                        {"a": victim, "b": bystander},
                    )
                ).scalars().all()
                assert owners == [bystander], table
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM user_tombstone WHERE digest_key_version = :v"),
                {"v": TOMBSTONE_VERSION},
            )
            await connection.execute(
                text("DELETE FROM keyring_check WHERE key_version = :v"), {"v": TOMBSTONE_VERSION}
            )
        await _cleanup(engine, bystander)
        await engine.dispose()


@pytest.mark.parametrize("version", [1, 3])
async def test_sk_y_token_cifrados_ida_y_vuelta_por_la_base(
    test_db_env: Settings, version: int
) -> None:
    """Lo guardado con `field_encryption` vuelve descifrable y no hay texto en claro."""
    await apply_migrations()
    keyring = Keyring(active_version=version, keys_by_version={version: os.urandom(32)})
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        user_id = await _new_user(connection)
    sk_ref = FieldRef("lastfm_link", "session_key_ciphertext", str(user_id))
    token_ref = FieldRef("lastfm_link_pending", "token_ciphertext", str(user_id))
    try:
        sk_cipher, sk_version = encrypt_field(keyring, KeyPurpose.USER_SECRETS, sk_ref, SESSION_KEY)
        token_cipher, token_version = encrypt_field(
            keyring, KeyPurpose.USER_SECRETS, token_ref, REQUEST_TOKEN
        )
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, 'T1Real', 't1real', :sk, :v, 'linked')"
                ),
                {"u": user_id, "sk": sk_cipher, "v": sk_version},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link_pending (user_id, token_hash, token_ciphertext, "
                    "token_key_version, expires_at) "
                    "VALUES (:u, :h, :t, :v, now() + interval '1 hour')"
                ),
                {"u": user_id, "h": os.urandom(32), "t": token_cipher, "v": token_version},
            )

        async with engine.connect() as connection:
            link = (
                await connection.execute(
                    text(
                        "SELECT session_key_ciphertext, session_key_key_version "
                        "FROM lastfm_link WHERE user_id = :u"
                    ),
                    {"u": user_id},
                )
            ).one()
            pending = (
                await connection.execute(
                    text(
                        "SELECT token_ciphertext, token_key_version "
                        "FROM lastfm_link_pending WHERE user_id = :u"
                    ),
                    {"u": user_id},
                )
            ).one()

        stored_sk, stored_sk_version = bytes(link[0]), link[1]
        stored_token, stored_token_version = bytes(pending[0]), pending[1]
        assert stored_sk_version == stored_token_version == version
        assert SESSION_KEY not in stored_sk
        assert REQUEST_TOKEN not in stored_token
        assert (
            decrypt_field(keyring, KeyPurpose.USER_SECRETS, sk_ref, stored_sk, stored_sk_version)
            == SESSION_KEY
        )
        assert (
            decrypt_field(
                keyring, KeyPurpose.USER_SECRETS, token_ref, stored_token, stored_token_version
            )
            == REQUEST_TOKEN
        )
        # Ningún campo textual de la fila lleva el valor en claro.
        async with engine.connect() as connection:
            as_text = (
                await connection.execute(
                    text("SELECT l::text || p::text FROM lastfm_link l "
                         "JOIN lastfm_link_pending p USING (user_id) WHERE l.user_id = :u"),
                    {"u": user_id},
                )
            ).scalar_one()
        assert SESSION_KEY.decode() not in as_text
        assert REQUEST_TOKEN.decode() not in as_text
    finally:
        await _cleanup(engine, user_id)
        await engine.dispose()
