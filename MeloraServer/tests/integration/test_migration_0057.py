"""Migración 0057 (M24a-1a F4, B3): `melora_app` no inserta en `security_journal_state` ni baja el contador.

Usa el rol real de la API (`app_database_url`). Cada intento que modifica se hace dentro de una transacción que se
deshace, para no dejar el contador movido a otras pruebas. Deja la base en `head` al terminar.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.integration.test_migrations import _alembic_version

PREVIOUS = "0056_security_journal"
_INSUFFICIENT_PRIVILEGE = "42501"
_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "melora"
    / "migrations"
    / "versions"
    / "0057_security_journal_grants.py"
)

_INSERT_STATE = "INSERT INTO security_journal_state (id, instance_id, journal_generation) VALUES (true, gen_random_uuid(), 0)"
_RAISE_GENERATION = "UPDATE security_journal_state SET journal_generation = journal_generation + 1"
_LOWER_GENERATION = "UPDATE security_journal_state SET journal_generation = journal_generation - 1"
_CHANGE_INSTANCE = "UPDATE security_journal_state SET instance_id = gen_random_uuid()"


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0057", _MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _sqlstate(url: str, sql: str, *, after_raising: bool = False) -> str | None:
    """SQLSTATE del fallo de `sql`, o `None` si funciona. Siempre deshace la transaccion.

    `after_raising` sube antes el contador, para que bajarlo no choque con `CHECK (journal_generation >= 0)`.
    """
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                if after_raising:
                    await connection.execute(text(_RAISE_GENERATION))
                await connection.execute(text(sql))
            except DBAPIError as error:
                return error.orig.sqlstate
            finally:
                await transaction.rollback()
            return None
    finally:
        await engine.dispose()


async def _generation_after_raise(url: str) -> int:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(text(_RAISE_GENERATION))
                return (await connection.execute(text("SELECT journal_generation FROM security_journal_state"))).scalar_one()
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def _assert_hardened(settings: Settings) -> None:
    module = _migration()
    app_url = settings.app_database_url
    assert await _sqlstate(app_url, _INSERT_STATE) == _INSUFFICIENT_PRIVILEGE
    assert await _sqlstate(app_url, _LOWER_GENERATION, after_raising=True) == module.SQLSTATE_GENERATION_DECREASED
    assert await _sqlstate(app_url, _RAISE_GENERATION) is None
    # La concesion por columnas ya impide al rol de la API tocar `instance_id`; el disparador lo cubre ademas
    # para cualquier rol, asi que se prueba tambien con el propietario.
    assert await _sqlstate(app_url, _CHANGE_INSTANCE) == _INSUFFICIENT_PRIVILEGE
    assert await _sqlstate(settings.owner_database_url, _CHANGE_INSTANCE) == module.SQLSTATE_STATE_IMMUTABLE
    assert (
        await _sqlstate(settings.owner_database_url, _LOWER_GENERATION, after_raising=True)
        == module.SQLSTATE_GENERATION_DECREASED
    )
    assert await _generation_after_raise(app_url) >= 1


async def test_0057_la_api_no_inserta_no_baja_y_si_sube(test_db_env: Settings) -> None:
    await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
    await _assert_hardened(test_db_env)


async def test_0057_downgrade_devuelve_la_concesion_y_upgrade_la_quita(test_db_env: Settings) -> None:
    await apply_migrations()
    try:
        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        app_url = test_db_env.app_database_url
        # Estado de la 0056: el INSERT se permite (llega a chocar con la fila unica, no con el permiso)...
        insert_state = await _sqlstate(app_url, _INSERT_STATE)
        assert insert_state is not None and insert_state != _INSUFFICIENT_PRIVILEGE
        # ...y no hay disparador: bajar el contador funcionaba.
        assert await _sqlstate(app_url, _LOWER_GENERATION, after_raising=True) is None

        await apply_migrations()
        await _assert_hardened(test_db_env)
    finally:
        await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
