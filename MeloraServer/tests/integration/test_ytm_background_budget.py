"""Concurrencia del presupuesto de fondo de YouTube Music (M23b S8i) contra PostgreSQL real.

Lo que un motor falso no prueba: que la reserva y el disyuntor son atómicos entre conexiones distintas.
Se usa el rol worker, que es el que lo usará en producción. La fila `id = 1` (migración 0047) se restaura
en una fixture después de cada prueba.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.personalization.ytm_budget_store import PostgresYtmBudgetStore, ResolutionClass, ReserveStatus
from melora.platform.config import Settings

_CONCURRENT_CALLS = 20
# Sin rellenado apreciable: 1 resolución/hora son ~0,0003 tokens/s, o sea ~0,02 tokens en el minuto de
# atraso de `refilled_at`. Así `tokens = k` da exactamente k concesiones, sin depender del reloj.
_NO_REFILL_PER_HOUR = 1
# El espaciado «0» no sirve con concurrencia: `now()` es el inicio de la transacción, y una transacción que
# empezó antes pero obtuvo el bloqueo después ve `refilled_at` (escrito por otra, más reciente) en su futuro y
# se rechaza por espaciado. Un intervalo negativo desplaza la guarda hacia el futuro y la desactiva de verdad.
_SPACING_DISABLED = -60

_RESTORE = (
    "UPDATE ytm_background_budget SET tokens = 20, breaker_open_until = NULL, rate_limited_streak = 0, "
    "refilled_at = now() - interval '1 minute', loved_tokens = 5, loved_refilled_at = now(), "
    "loved_incremental_demand_until = NULL, loved_bulk_demand_until = NULL WHERE id = 1"
)
# Estas pruebas miden el cubo común: el subcubo de loved (M22b) se vacía y sin sellos para que `mix` no lo toque.
_SET_ROW = (
    "UPDATE ytm_background_budget SET tokens = :tokens, loved_tokens = 0, loved_refilled_at = now(), "
    "loved_incremental_demand_until = NULL, loved_bulk_demand_until = NULL, "
    "refilled_at = now() - make_interval(secs => CAST(:age_seconds AS double precision)), "
    "breaker_open_until = CASE WHEN CAST(:breaker_seconds AS double precision) IS NULL THEN NULL "
    "ELSE now() + make_interval(secs => CAST(:breaker_seconds AS double precision)) END WHERE id = 1"
)


@pytest.fixture
async def worker_engine(test_db_env: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)

    async def restore() -> None:
        # El owner repone la fila aunque una prueba la haya borrado.
        async with owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO ytm_background_budget (id, tokens, refilled_at) "
                    "VALUES (1, 20, now() - interval '1 minute') ON CONFLICT (id) DO NOTHING"
                )
            )
            await connection.execute(text(_RESTORE))

    await restore()
    try:
        yield engine
    finally:
        await restore()
        await owner_engine.dispose()
        await engine.dispose()


async def _set_row(
    engine: AsyncEngine, *, tokens: float, age_seconds: int = 60, breaker_seconds: int | None = None
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(_SET_ROW),
            {"tokens": tokens, "age_seconds": age_seconds, "breaker_seconds": breaker_seconds},
        )


async def _read_row(engine: AsyncEngine):
    async with engine.connect() as connection:
        return (
            await connection.execute(
                text(
                    "SELECT tokens, rate_limited_streak, "
                    "EXTRACT(EPOCH FROM (breaker_open_until - now())) AS breaker_in_seconds "
                    "FROM ytm_background_budget WHERE id = 1"
                )
            )
        ).one()


async def _burst(store: PostgresYtmBudgetStore) -> list[bool]:
    results = await asyncio.gather(*(store.try_reserve(klass=ResolutionClass.MIX) for _ in range(_CONCURRENT_CALLS)))
    return [result.granted for result in results]


async def test_burst_never_grants_more_than_the_tokens_available(worker_engine: AsyncEngine) -> None:
    await _set_row(worker_engine, tokens=5)
    store = PostgresYtmBudgetStore(
        worker_engine, resolutions_per_hour=_NO_REFILL_PER_HOUR, min_interval_seconds=_SPACING_DISABLED
    )

    results = await _burst(store)

    assert sum(results) == 5


async def test_burst_with_spacing_grants_only_one(worker_engine: AsyncEngine) -> None:
    await _set_row(worker_engine, tokens=20)
    store = PostgresYtmBudgetStore(worker_engine, min_interval_seconds=5)

    results = await _burst(store)

    assert sum(results) == 1


async def test_spacing_refusal_says_how_long_to_wait_and_a_missing_token_does_not(
    worker_engine: AsyncEngine,
) -> None:
    await _set_row(worker_engine, tokens=20)
    store = PostgresYtmBudgetStore(worker_engine, min_interval_seconds=5)

    assert (await store.try_reserve(klass=ResolutionClass.MIX)).granted
    spaced = await store.try_reserve(klass=ResolutionClass.MIX)

    assert spaced.status is ReserveStatus.SPACING
    assert 0 < spaced.wait_seconds <= 5

    await _set_row(worker_engine, tokens=0, age_seconds=0)
    assert (await store.try_reserve(klass=ResolutionClass.MIX)).status is ReserveStatus.DENIED


async def test_open_breaker_is_denied_not_spacing(worker_engine: AsyncEngine) -> None:
    await _set_row(worker_engine, tokens=20, age_seconds=0, breaker_seconds=600)
    store = PostgresYtmBudgetStore(worker_engine, min_interval_seconds=5)

    assert (await store.try_reserve(klass=ResolutionClass.MIX)).status is ReserveStatus.DENIED


async def test_open_breaker_grants_none(worker_engine: AsyncEngine) -> None:
    await _set_row(worker_engine, tokens=20, breaker_seconds=600)
    store = PostgresYtmBudgetStore(worker_engine, min_interval_seconds=_SPACING_DISABLED)

    results = await _burst(store)

    assert sum(results) == 0


async def test_concurrent_rate_limited_calls_use_the_previous_streak_each(worker_engine: AsyncEngine) -> None:
    store = PostgresYtmBudgetStore(worker_engine)

    await asyncio.gather(store.record_rate_limited(0.0), store.record_rate_limited(0.0))

    row = await _read_row(worker_engine)
    assert row.rate_limited_streak == 2
    # Racha previa 0 -> 5 min; racha previa 1 -> 10 min. La segunda transacción espera el bloqueo de fila y
    # lee la racha ya subida, así que el disyuntor final es el de 10 min, no dos lecturas de 0.
    assert 9 * 60 < row.breaker_in_seconds <= 10 * 60


async def test_missing_row_returns_false_without_raising(
    worker_engine: AsyncEngine, test_db_env: Settings
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            await connection.execute(text("DELETE FROM ytm_background_budget WHERE id = 1"))
        store = PostgresYtmBudgetStore(worker_engine)

        assert (await store.try_reserve(klass=ResolutionClass.MIX)).status is ReserveStatus.DENIED
    finally:
        await owner_engine.dispose()


async def test_refill_grants_and_caps_tokens_at_capacity(worker_engine: AsyncEngine) -> None:
    await _set_row(worker_engine, tokens=0, age_seconds=3600)
    store = PostgresYtmBudgetStore(worker_engine, min_interval_seconds=5)

    granted = (await store.try_reserve(klass=ResolutionClass.MIX)).granted

    assert granted is True
    row = await _read_row(worker_engine)
    # 120/h durante una hora rellenaría 120, pero la capacidad topa en 15; la reserva cobra 1.
    assert float(row.tokens) == pytest.approx(14, abs=0.01)
