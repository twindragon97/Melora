"""Migración 0075 (M25 P1, R-1/R-2/R-3): el espejo del diario no admite líneas forjadas, para ningún rol.

Incluye la medición de ADR-0044 §6.3: el patrón de reproducción (subir +1, INSERT con `journaled_at` NULL,
UPDATE a valor, en una misma transacción) lo admite el disparador. Cada intento se deshace.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

_BUMP = "UPDATE security_journal_state SET journal_generation = journal_generation + 1"
_BUMP_BY_TWO = "UPDATE security_journal_state SET journal_generation = journal_generation + 2"
_LOWER = "UPDATE security_journal_state SET journal_generation = journal_generation - 1"
_INSERT = (
    "INSERT INTO security_journal_entry (generation, kind, payload, at, journaled_at) "
    "VALUES ((SELECT journal_generation FROM security_journal_state) + :offset, 'journal_initialized', "
    "'{{}}'::jsonb, now(), {journaled_at})"
)
_MARK = "UPDATE security_journal_entry SET journaled_at = {value} WHERE generation = (SELECT journal_generation FROM security_journal_state)"



def _load_migration() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"
    spec = importlib.util.spec_from_file_location("migration_0075", path / "0075_security_journal_hardening.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MIGRATION = _load_migration()
ME_LOWER = _MIGRATION.SQLSTATE_GENERATION_DECREASED
ME_NOT_PLUS_ONE = _MIGRATION.SQLSTATE_GENERATION_NOT_PLUS_ONE
ME_INSERT = _MIGRATION.SQLSTATE_ENTRY_NOT_NEXT_PENDING
ME_TRANSITION = _MIGRATION.SQLSTATE_JOURNALED_AT_TRANSITION


def _insert(offset: int = 0, journaled_at: str = "NULL") -> str:
    return _INSERT.format(journaled_at=journaled_at).replace(":offset", str(offset))


async def _run(url: str, *statements: str) -> str | None:
    """SQLSTATE del primer fallo de la secuencia, o `None`. Siempre deshace."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                for statement in statements:
                    await connection.execute(text(statement))
            except DBAPIError as error:
                return error.orig.sqlstate
            finally:
                await transaction.rollback()
            return None
    finally:
        await engine.dispose()


@pytest.fixture(params=["app", "owner"])
async def role_url(request: pytest.FixtureRequest, test_db_env: Settings) -> str:
    await apply_migrations()
    return test_db_env.app_database_url if request.param == "app" else test_db_env.owner_database_url


async def test_r1_la_generacion_solo_sube_exactamente_uno(role_url: str) -> None:
    assert await _run(role_url, _BUMP) is None
    assert await _run(role_url, _BUMP_BY_TWO) == ME_NOT_PLUS_ONE
    assert await _run(role_url, _BUMP, _LOWER) == ME_LOWER
    assert await _run(role_url, _BUMP, _BUMP, _BUMP) is None


async def test_r2_el_insert_exige_generacion_actual_y_pendiente(role_url: str) -> None:
    assert await _run(role_url, _BUMP, _insert()) is None
    assert await _run(role_url, _insert()) is None  # la generacion actual es valida aunque no se suba el contador
    assert await _run(role_url, _BUMP, _insert(offset=1)) == ME_INSERT  # generacion futura
    assert await _run(role_url, _BUMP, _insert(offset=-1)) == ME_INSERT  # generacion pasada
    assert await _run(role_url, _BUMP, _insert(journaled_at="now()")) == ME_INSERT  # ya volcada


async def test_r3_journaled_at_solo_pasa_de_null_a_valor(role_url: str) -> None:
    pending = (_BUMP, _insert())
    assert await _run(role_url, *pending, _MARK.format(value="now()")) is None
    assert await _run(role_url, *pending, _MARK.format(value="NULL")) == ME_TRANSITION
    assert (
        await _run(role_url, *pending, _MARK.format(value="now()"), _MARK.format(value="now() + interval '1 s'"))
        == ME_TRANSITION
    )
    assert await _run(role_url, *pending, _MARK.format(value="now()"), _MARK.format(value="NULL")) == ME_TRANSITION


async def test_el_patron_de_reproduccion_cabe_en_una_transaccion(role_url: str) -> None:
    """ADR-0044 §6.3: por cada generacion, subir +1, insertar con `journaled_at` NULL y marcarla; varias seguidas."""
    step = (_BUMP, _insert(), _MARK.format(value="now()"))
    assert await _run(role_url, *step) is None
    assert await _run(role_url, *step, *step, *step) is None
