"""`PostgresPacerStore` contra PostgreSQL real (M23a S4): el SQL de la tasa adaptativa.

Se ejecuta con el rol del worker, que es quien lo usará: si le faltara un permiso sobre
`lastfm_instance_state` fallaría aquí. La fila única se deja en 1.0 / 0 al terminar.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.gate_store import PostgresPacerStore
from melora.lastfm.pacer import PacerSettings
from melora.platform.config import Settings

SETTINGS = PacerSettings()


@pytest.fixture
async def stores(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)

    async def put(rate: float, streak: int) -> None:
        async with owner.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE lastfm_instance_state SET rate_per_second = :r, success_streak = :s "
                    "WHERE id = 1"
                ),
                {"r": rate, "s": streak},
            )

    async def state() -> tuple[float, int]:
        async with owner.connect() as connection:
            row = (
                await connection.execute(
                    text("SELECT rate_per_second, success_streak FROM lastfm_instance_state WHERE id = 1")
                )
            ).one()
        return row[0], row[1]

    await put(1.0, 0)
    try:
        yield PostgresPacerStore(worker), put, state
    finally:
        await put(1.0, 0)
        await owner.dispose()
        await worker.dispose()


async def test_read_rate_devuelve_float(stores) -> None:
    store, put, _ = stores
    await put(1.25, 0)
    rate = await store.read_rate()
    assert type(rate) is float
    assert rate == 1.25


async def test_cruzar_los_300_sube_y_conserva_el_resto_de_la_racha(stores) -> None:
    store, put, state = stores
    await store.record_successes(299, SETTINGS)
    assert await state() == (1.0, 299)
    await store.record_successes(1, SETTINGS)
    rate, streak = await state()
    assert rate == pytest.approx(1.05) and streak == 0

    await put(1.0, 250)
    await store.record_successes(100, SETTINGS)
    rate, streak = await state()
    assert rate == pytest.approx(1.05) and streak == 50

    await put(1.0, 0)
    await store.record_successes(650, SETTINGS)
    rate, streak = await state()
    assert rate == pytest.approx(1.10) and streak == 50


async def test_dos_escritores_concurrentes_no_pierden_incrementos(stores) -> None:
    store, _, state = stores
    await asyncio.gather(*(store.record_successes(30, SETTINGS) for _ in range(20)))
    rate, streak = await state()
    assert rate == pytest.approx(1.10) and streak == 0


async def test_techo_y_suelo(stores) -> None:
    store, put, state = stores
    await put(1.99, 0)
    await store.record_successes(300, SETTINGS)
    assert (await state())[0] == 2.0
    await store.record_successes(3000, SETTINGS)
    assert (await state())[0] == 2.0

    await put(0.3, 0)
    await store.record_rate_limit(SETTINGS)
    assert (await state())[0] == pytest.approx(0.2)
    await store.record_rate_limit(SETTINGS)
    assert (await state())[0] == pytest.approx(0.2)


async def test_un_29_reduce_a_la_mitad_y_pone_la_racha_a_cero(stores) -> None:
    store, put, state = stores
    await put(1.0, 120)
    await store.record_rate_limit(SETTINGS)
    rate, streak = await state()
    assert rate == pytest.approx(0.5) and streak == 0
