"""El disparador de `app_user` (migración 0055, M24a-1a, N3) contra la `melora_ci` real.

El digest de un usuario es su identidad pseudónima: una vez escrito no se puede reescribir
(m24a-users.md §1.7). Estas pruebas comprueban el SQLSTATE concreto de cada rechazo, no
"algún error": un disparador que fallara por otra razón (un CHECK, una FK) pasaría una
prueba de "lanza algo" sin defender nada.
"""

from __future__ import annotations

import asyncio
import importlib
import random
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.config import Settings
from tests.integration.test_owner_bootstrap import _truncate_identity_tables
from tests.support.subject_digest import TEST_DIGEST_VERSION, test_subject_digest

# El nombre del módulo empieza por dígito: no se puede importar con `import`.
_MIGRATION = importlib.import_module("melora.migrations.versions.0055_user_subject_digest")
_TRIGGER_NAME = _MIGRATION._TRIGGER_NAME

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_BLOCKED_POLL_SECONDS = 10.0
_STEP_TIMEOUT_SECONDS = 15.0

_INSERT_USER = (
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
    "created_at, updated_at, subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, 'Trigger', "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    "'listener', 'active', now(), now(), :digest, :version)"
)


async def _clean(settings: Settings) -> None:
    await _truncate_identity_tables(settings)
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            # `security_journal_entry` referencia `user_tombstone`: va en la misma sentencia, sin CASCADE.
            await connection.execute(text("TRUNCATE user_tombstone, security_journal_entry"))
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _empty_state(test_db_env: Settings) -> AsyncIterator[None]:
    await _clean(test_db_env)
    yield
    await _clean(test_db_env)


@pytest.fixture
async def engine(test_db_env: Settings) -> AsyncIterator[AsyncEngine]:
    created = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        yield created
    finally:
        await created.dispose()


def _sqlstate(error: DBAPIError) -> str | None:
    """SQLSTATE de la excepción de asyncpg, que SQLAlchemy envuelve en `orig`."""
    original = error.orig
    for candidate in (original, getattr(original, "__cause__", None)):
        code = getattr(candidate, "sqlstate", None)
        if code:
            return code
    return None


async def _insert_user(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    digest: bytes | None,
    version: int | None,
) -> None:
    await connection.execute(
        text(_INSERT_USER),
        {
            "id": user_id,
            "username": f"u-{user_id.hex[:12]}",
            "email": f"{user_id.hex[:12]}@example.test",
            "digest": digest,
            "version": version,
        },
    )


async def _insert_legacy_user_without_digest(engine: AsyncEngine, user_id: uuid.UUID) -> None:
    """Una cuenta anterior a 0055: el disparador no deja insertarla, así que se apaga en la misma transacción.

    `DISABLE TRIGGER` es transaccional: si algo falla, el rollback lo deja activo.
    """
    async with engine.begin() as connection:
        await connection.execute(text(f"ALTER TABLE app_user DISABLE TRIGGER {_TRIGGER_NAME}"))
        await _insert_user(connection, user_id, None, None)
        await connection.execute(text(f"ALTER TABLE app_user ENABLE TRIGGER {_TRIGGER_NAME}"))


async def _insert_tombstone(engine: AsyncEngine, digest: bytes) -> None:
    pseudonym = "deleted-user:" + "".join(random.choices(_CROCKFORD, k=26))
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, "
                "deleted_at) VALUES (:id, :digest, :version, :pseudonym, now())"
            ),
            {
                "id": uuid.uuid4(),
                "digest": digest,
                "version": TEST_DIGEST_VERSION,
                "pseudonym": pseudonym,
            },
        )


async def _stored_pair(engine: AsyncEngine, user_id: uuid.UUID) -> tuple[bytes | None, int | None]:
    async with engine.connect() as connection:
        row = (
            await connection.execute(
                text("SELECT subject_digest, digest_key_version FROM app_user WHERE id = :id"),
                {"id": user_id},
            )
        ).one()
    return (bytes(row[0]) if row[0] is not None else None, row[1])


async def _insert_user_with_digest(engine: AsyncEngine) -> tuple[uuid.UUID, bytes]:
    user_id = uuid.uuid4()
    digest = test_subject_digest(user_id)
    async with engine.begin() as connection:
        await _insert_user(connection, user_id, digest, TEST_DIGEST_VERSION)
    return user_id, digest


async def _update_pair(
    engine: AsyncEngine, user_id: uuid.UUID, digest: bytes | None, version: int | None
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE app_user SET subject_digest = :digest, digest_key_version = :version "
                "WHERE id = :id"
            ),
            {"id": user_id, "digest": digest, "version": version},
        )


async def test_cambiar_el_digest_de_una_cuenta_falla_con_inmutable(engine: AsyncEngine) -> None:
    user_id, _ = await _insert_user_with_digest(engine)
    other = test_subject_digest(uuid.uuid4())

    with pytest.raises(DBAPIError) as excinfo:
        await _update_pair(engine, user_id, other, TEST_DIGEST_VERSION)

    assert _sqlstate(excinfo.value) == _MIGRATION.SQLSTATE_DIGEST_IMMUTABLE


async def test_poner_el_digest_a_null_falla(engine: AsyncEngine) -> None:
    user_id, digest = await _insert_user_with_digest(engine)

    with pytest.raises(DBAPIError) as excinfo:
        await _update_pair(engine, user_id, None, None)

    assert _sqlstate(excinfo.value) == _MIGRATION.SQLSTATE_DIGEST_IMMUTABLE
    assert await _stored_pair(engine, user_id) == (digest, TEST_DIGEST_VERSION)


async def test_cambiar_solo_la_version_falla(engine: AsyncEngine) -> None:
    user_id, digest = await _insert_user_with_digest(engine)

    with pytest.raises(DBAPIError) as excinfo:
        await _update_pair(engine, user_id, digest, TEST_DIGEST_VERSION + 1)

    assert _sqlstate(excinfo.value) == _MIGRATION.SQLSTATE_DIGEST_IMMUTABLE


async def test_escribir_solo_una_de_las_dos_columnas_falla_con_parcial(
    engine: AsyncEngine,
) -> None:
    legacy_id = uuid.uuid4()
    await _insert_legacy_user_without_digest(engine, legacy_id)

    async with engine.begin() as connection:
        savepoint = await connection.begin_nested()
        with pytest.raises(DBAPIError) as only_digest:
            await connection.execute(
                text("UPDATE app_user SET subject_digest = :d WHERE id = :id"),
                {"id": legacy_id, "d": test_subject_digest(legacy_id)},
            )
        await savepoint.rollback()
    # El CHECK `ck_app_user_digest_pair` también lo impediría, pero el disparador (BEFORE) va primero.
    assert _sqlstate(only_digest.value) == _MIGRATION.SQLSTATE_DIGEST_PARTIAL

    with pytest.raises(DBAPIError) as only_version:
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE app_user SET digest_key_version = 1 WHERE id = :id"),
                {"id": legacy_id},
            )
    assert _sqlstate(only_version.value) == _MIGRATION.SQLSTATE_DIGEST_PARTIAL
    assert await _stored_pair(engine, legacy_id) == (None, None)


async def test_insertar_un_usuario_sin_digest_falla_con_requerido(engine: AsyncEngine) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with engine.begin() as connection:
            await _insert_user(connection, uuid.uuid4(), None, None)

    assert _sqlstate(excinfo.value) == _MIGRATION.SQLSTATE_DIGEST_REQUIRED


async def test_insertar_con_un_digest_con_tombstone_falla(engine: AsyncEngine) -> None:
    user_id = uuid.uuid4()
    digest = test_subject_digest(user_id)
    await _insert_tombstone(engine, digest)

    with pytest.raises(DBAPIError) as excinfo:
        async with engine.begin() as connection:
            await _insert_user(connection, user_id, digest, TEST_DIGEST_VERSION)

    assert _sqlstate(excinfo.value) == _MIGRATION.SQLSTATE_DIGEST_TOMBSTONED


async def test_rellenar_una_cuenta_anterior_con_un_digest_con_tombstone_falla(
    engine: AsyncEngine,
) -> None:
    legacy_id = uuid.uuid4()
    await _insert_legacy_user_without_digest(engine, legacy_id)
    digest = test_subject_digest(legacy_id)
    await _insert_tombstone(engine, digest)

    with pytest.raises(DBAPIError) as excinfo:
        await _update_pair(engine, legacy_id, digest, TEST_DIGEST_VERSION)

    assert _sqlstate(excinfo.value) == _MIGRATION.SQLSTATE_DIGEST_TOMBSTONED
    assert await _stored_pair(engine, legacy_id) == (None, None)


async def test_el_relleno_de_una_cuenta_anterior_y_reescribir_el_mismo_par_se_admiten(
    engine: AsyncEngine,
) -> None:
    """El contrapeso de las pruebas de rechazo: el camino legítimo no queda cerrado por error."""
    legacy_id = uuid.uuid4()
    await _insert_legacy_user_without_digest(engine, legacy_id)
    digest = test_subject_digest(legacy_id)

    await _update_pair(engine, legacy_id, digest, TEST_DIGEST_VERSION)
    await _update_pair(engine, legacy_id, digest, TEST_DIGEST_VERSION)

    assert await _stored_pair(engine, legacy_id) == (digest, TEST_DIGEST_VERSION)


async def _wait_until_blocked_on_lock(engine: AsyncEngine, blocked_pid: int) -> None:
    async def poll() -> None:
        while True:
            async with engine.connect() as connection:
                wait_type = (
                    await connection.execute(
                        text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid"),
                        {"pid": blocked_pid},
                    )
                ).scalar_one_or_none()
            if wait_type == "Lock":
                return
            await asyncio.sleep(0.05)

    await asyncio.wait_for(poll(), timeout=_BLOCKED_POLL_SECONDS)


async def test_dos_rellenos_concurrentes_no_fallan_y_dejan_el_mismo_valor(
    engine: AsyncEngine,
) -> None:
    legacy_id = uuid.uuid4()
    await _insert_legacy_user_without_digest(engine, legacy_id)
    digest = test_subject_digest(legacy_id)
    update = text(
        "UPDATE app_user SET subject_digest = :digest, digest_key_version = :version WHERE id = :id"
    )
    params = {"id": legacy_id, "digest": digest, "version": TEST_DIGEST_VERSION}

    async with engine.connect() as first, engine.connect() as second:
        await first.begin()
        await first.execute(update, params)  # `first` retiene el bloqueo de la fila
        second_pid = (await second.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        await second.rollback()
        await second.begin()

        second_task = asyncio.create_task(second.execute(update, params))
        try:
            await _wait_until_blocked_on_lock(engine, second_pid)
            assert not second_task.done()
            await first.commit()
            # `second` se desbloquea, ve la fila ya rellena y el disparador admite el mismo par.
            await asyncio.wait_for(second_task, timeout=_STEP_TIMEOUT_SECONDS)
            await second.commit()
        finally:
            if not second_task.done():
                second_task.cancel()
            await first.rollback()
            await second.rollback()

    assert await _stored_pair(engine, legacy_id) == (digest, TEST_DIGEST_VERSION)
