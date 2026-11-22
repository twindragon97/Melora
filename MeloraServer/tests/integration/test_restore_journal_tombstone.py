"""0078 `restore_journal_tombstone`: la funcion que permite al paso 3 escribir tombstones con `melora_app`.

Todo dentro de transacciones que se deshacen; `restore_reconciliation` (compartida) nunca queda fuera de `idle`.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import generate_pseudonym
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.security_journal.reconcile import EffectiveRecord, restore_tombstones

pytestmark = pytest.mark.asyncio

_CALL = text(
    "SELECT public.restore_journal_tombstone(:id, :d, 1, :p, :t)"
)
_CLAIM = text(
    "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'test', "
    "lease_expires_at = now() + interval '1 hour' WHERE id = 1"
)


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def app_connection(test_db_env: Settings):
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
        assert (await conn.execute(text("SELECT session_user"))).scalar_one() == "melora_app"
        try:
            yield conn
        finally:
            await conn.rollback()
    await engine.dispose()


@pytest.fixture
async def owner_connection(test_db_env: Settings):
    """La conexion con la que la reconciliacion corre en produccion (ADR-0004 §8.4)."""
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
        assert (await conn.execute(text("SELECT session_user"))).scalar_one() == "melora_owner"
        try:
            yield conn
        finally:
            await conn.rollback()
    await engine.dispose()


def _args() -> dict:
    return {
        "id": uuid.uuid4(), "d": secrets.token_bytes(32), "p": generate_pseudonym(),
        "t": datetime(2026, 11, 1, tzinfo=timezone.utc),
    }


async def test_con_la_reconciliacion_running_el_propietario_restaura_por_la_funcion(
    owner_connection: AsyncConnection,
) -> None:
    app_connection = owner_connection
    await app_connection.execute(_CLAIM)
    digest = secrets.token_bytes(32)
    record = EffectiveRecord(
        generation=2, subject_digest=digest, digest_key_version=1, at="2026-11-01T00:00:00.000000Z",
        payload={"tombstone": {
            "id": str(uuid.uuid4()), "subject_digest": digest.hex(), "digest_key_version": 1,
            "pseudonym": generate_pseudonym(), "deleted_at": "2026-11-01T00:00:00.000000Z",
        }},
    )
    result = await restore_tombstones(app_connection, [record])
    assert (result.inserted, result.already_present) == (1, 0)
    again = await restore_tombstones(app_connection, [record])
    assert (again.inserted, again.already_present) == (0, 1)


async def test_con_la_fila_en_idle_la_funcion_falla(owner_connection: AsyncConnection) -> None:
    app_connection = owner_connection
    state = (await app_connection.execute(text("SELECT state FROM restore_reconciliation WHERE id = 1"))).scalar_one()
    assert state == "idle"
    with pytest.raises(DBAPIError, match="no hay una reconciliacion reclamada"):
        await app_connection.execute(_CALL, _args())


async def test_melora_app_sigue_sin_poder_insertar_directamente(app_connection: AsyncConnection) -> None:
    # Ya no puede ni reclamar la reconciliacion (0082), asi que el INSERT se prueba sin ella: el permiso de tabla
    # es lo que se comprueba, no el estado.
    privileges = (
        await app_connection.execute(
            text(
                "SELECT has_table_privilege('melora_app', 'user_tombstone', 'INSERT'), "
                "has_table_privilege('melora_app', 'user_tombstone', 'UPDATE'), "
                "has_table_privilege('melora_app', 'user_tombstone', 'DELETE')"
            )
        )
    ).one()
    assert tuple(privileges) == (False, False, False)
    arguments = _args()
    with pytest.raises(ProgrammingError, match="permission denied"):
        await app_connection.execute(
            text(
                "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
                "VALUES (:id, :d, 1, :p, :t)"
            ),
            arguments,
        )


async def test_la_funcion_fija_el_search_path_y_ningun_rol_de_servicio_ejecuta(app_connection: AsyncConnection) -> None:
    row = (
        await app_connection.execute(
            text(
                "SELECT p.proconfig, p.prosecdef, pg_get_userbyid(p.proowner) AS owner, "
                "has_function_privilege('melora_app', p.oid, 'EXECUTE') AS app_can, "
                "has_function_privilege('melora_worker', p.oid, 'EXECUTE') AS worker_can, "
                "has_function_privilege('melora_backup', p.oid, 'EXECUTE') AS backup_can "
                "FROM pg_proc AS p WHERE p.proname = 'restore_journal_tombstone'"
            )
        )
    ).one()
    assert row.proconfig == ["search_path=pg_catalog, pg_temp"]
    assert row.prosecdef is True
    assert row.owner == "melora_owner"
    assert (row.app_can, row.worker_can, row.backup_can) == (False, False, False)
