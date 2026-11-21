"""`delete_user_account(uuid, text, boolean)` con `p_reconciling` NULL (migración 0081, M25 P4 ronda dos, F2).

Sin la guarda de la 0081, NULL desactivaba a la vez la comprobación de reconciliación reclamada (paso 0) y la exigencia de
la entrada `users.delete` en la auditoría (paso 3, A2/N1). Todo corre como `melora_owner` en una transacción que se
revierte siempre: `melora_ci` es compartida y no queda nada cambiado.
"""

from __future__ import annotations

import importlib
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

_null_migration = importlib.import_module("melora.migrations.versions.0081_delete_user_reconciling_not_null")
_base_migration = importlib.import_module("melora.migrations.versions.0064_delete_user_account")
_reconciling_migration = importlib.import_module("melora.migrations.versions.0079_delete_user_reconciling")
ME_RECONCILING_NULL = _null_migration.SQLSTATE_RECONCILING_NULL
ME_AUDIT_ENTRY_MISSING = _base_migration.SQLSTATE_AUDIT_ENTRY_MISSING
ME_RECONCILIATION_NOT_RUNNING = _reconciling_migration.SQLSTATE_RECONCILIATION_NOT_RUNNING

_PSEUDONYM = "deleted-user:01ARZ3NDEKTSV4RRFFQ69G5FAV"
_CALL = text("SELECT * FROM public.delete_user_account(:target, :pseudonym, CAST(:reconciling AS boolean))")
_INSERT_USER = text(
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, created_at, "
    "updated_at, subject_digest, digest_key_version) VALUES (:id, :username, :username || '@x.test', 'S', "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', 'listener', 'active', now(), now(), "
    "sha256(convert_to(:digest_seed, 'UTF8')), 1)"
)


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@asynccontextmanager
async def _owner_transaction(settings: Settings) -> AsyncIterator[AsyncConnection]:
    """Conexión como `melora_owner` con una transacción abierta que SIEMPRE se revierte al salir."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            assert (await connection.execute(text("SELECT session_user"))).scalar_one() == settings.db_owner.user
            await connection.rollback()
            transaction = await connection.begin()
            try:
                yield connection
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def _sqlstate_of_call(connection: AsyncConnection, target: uuid.UUID, reconciling: bool | None) -> str:
    with pytest.raises(DBAPIError) as raised:
        await connection.execute(_CALL, {"target": target, "pseudonym": _PSEUDONYM, "reconciling": reconciling})
    return raised.value.orig.sqlstate


async def test_null_reconciling_is_rejected(test_db_env: Settings) -> None:
    async with _owner_transaction(test_db_env) as connection:
        assert await _sqlstate_of_call(connection, uuid.uuid4(), None) == ME_RECONCILING_NULL


async def test_null_reconciling_does_not_delete_an_account_without_audit(test_db_env: Settings) -> None:
    """El escenario real: cuenta existente, sin entrada de auditoría. Con NULL no se borra nada."""
    user_id = uuid.uuid4()
    async with _owner_transaction(test_db_env) as connection:
        await connection.execute(
            _INSERT_USER, {"id": user_id, "username": "nullrec-" + user_id.hex[:12], "digest_seed": str(user_id)}
        )
        assert await _sqlstate_of_call(connection, user_id, None) == ME_RECONCILING_NULL
        # Tras el error la transacción está abortada; el rollback del gestor la deshace entera.


async def test_control_false_without_audit_entry_keeps_failing_with_the_audit_error(test_db_env: Settings) -> None:
    user_id = uuid.uuid4()
    async with _owner_transaction(test_db_env) as connection:
        await connection.execute(
            _INSERT_USER, {"id": user_id, "username": "nullrec-" + user_id.hex[:12], "digest_seed": str(user_id)}
        )
        assert await _sqlstate_of_call(connection, user_id, False) == ME_AUDIT_ENTRY_MISSING


async def test_control_true_without_claimed_reconciliation_keeps_failing_with_the_state_error(
    test_db_env: Settings,
) -> None:
    async with _owner_transaction(test_db_env) as connection:
        state = (await connection.execute(text("SELECT state FROM restore_reconciliation WHERE id = 1"))).scalar_one()
        assert state != "running", "la prueba exige que la reconciliacion no este reclamada"
        assert await _sqlstate_of_call(connection, uuid.uuid4(), True) == ME_RECONCILIATION_NOT_RUNNING
