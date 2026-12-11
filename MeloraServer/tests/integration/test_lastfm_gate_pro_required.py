"""El SQL del estado "Last.fm exige Pro" en `PostgresGateStore` contra `melora_ci`."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.lastfm.gate_store import PostgresGateStore
from melora.platform.config import Settings

_RESET = text(
    "UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL, "
    "love_reconcile_requested_at = NULL WHERE id = 1"
)
_COLUMNS = text(
    "SELECT pro_required_since, pro_probe_due_at, love_reconcile_requested_at "
    "FROM lastfm_instance_state WHERE id = 1"
)


@pytest.fixture
async def owner(test_db_env: Settings):
    await apply_migrations()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.execute(_RESET)
    yield engine
    async with engine.begin() as connection:
        await connection.execute(_RESET)
    await engine.dispose()


@pytest.fixture
async def store(test_db_env: Settings, owner):
    engine = create_app_engine(test_db_env)
    yield PostgresGateStore(engine)
    await engine.dispose()


async def _columns(owner):
    async with owner.connect() as connection:
        return (await connection.execute(_COLUMNS)).one()


@pytest.mark.asyncio
async def test_solo_la_primera_transicion_registra(store: PostgresGateStore, owner) -> None:
    results = await asyncio.gather(*(store.record_pro_required(3600.0) for _ in range(5)))
    assert results.count(True) == 1
    row = await _columns(owner)
    assert row.pro_required_since is not None and row.pro_probe_due_at is not None


@pytest.mark.asyncio
async def test_la_reserva_de_la_sonda_solo_la_gana_una_llamada(store: PostgresGateStore, owner) -> None:
    assert await store.reserve_pro_probe(3600.0) is False
    await store.record_pro_required(3600.0)
    assert await store.reserve_pro_probe(3600.0) is False
    async with owner.begin() as connection:
        await connection.execute(text("UPDATE lastfm_instance_state SET pro_probe_due_at = now() WHERE id = 1"))
    results = await asyncio.gather(*(store.reserve_pro_probe(3600.0) for _ in range(5)))
    assert results.count(True) == 1


@pytest.mark.asyncio
async def test_clear_pide_la_reconciliacion_y_renueva_la_cola(store: PostgresGateStore, owner) -> None:
    assert await store.clear_pro_required() is False
    assert (await _columns(owner)).love_reconcile_requested_at is None
    await store.record_pro_required(3600.0)
    assert await store.clear_pro_required() is True
    row = await _columns(owner)
    assert row.pro_required_since is None and row.pro_probe_due_at is None
    assert row.love_reconcile_requested_at is not None
    state = await store.read_state()
    assert state.pro_required is False
    assert state.love_reconcile_requested_at == row.love_reconcile_requested_at


@pytest.mark.asyncio
async def test_el_check_exige_las_dos_columnas_del_aviso_juntas(owner) -> None:
    with pytest.raises(DBAPIError, match="ck_lastfm_instance_state_pro_pair"):
        async with owner.begin() as connection:
            await connection.execute(
                text("UPDATE lastfm_instance_state SET pro_required_since = now() WHERE id = 1")
            )
