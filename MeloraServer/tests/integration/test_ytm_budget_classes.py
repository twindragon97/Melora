"""Clases de resolución del presupuesto de YouTube Music (M22b I3, ADR-0037 §4) contra PostgreSQL real.

Prueba la SQL de `try_reserve(klass=klass)` y `renew_loved_demand`: qué cubo gasta cada clase, el bloqueo de `mix`
mientras `loved_incremental` tiene demanda, y que disyuntor y espaciado valen para las tres clases. Se usa el rol
worker; la fila `id = 1` se restaura después de cada prueba.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.personalization.ytm_budget_store import (
    DEMAND_STAMP_TTL_SECONDS,
    PostgresYtmBudgetStore,
    ReserveStatus,
    ResolutionClass,
)
from melora.platform.config import Settings

# Sin rellenado apreciable (~0,01 fichas en el minuto de atraso de `refilled_at`).
_NO_REFILL_PER_HOUR = 1
# Intervalo negativo: desactiva de verdad la guarda de espaciado, también con concurrencia.
_SPACING_DISABLED = -60
_TOLERANCE = 0.05
_LOVED_CLASSES = [ResolutionClass.LOVED_INCREMENTAL, ResolutionClass.LOVED_BULK]
_ALL_CLASSES = [ResolutionClass.MIX, *_LOVED_CLASSES]

_RESTORE = (
    "UPDATE ytm_background_budget SET tokens = 20, breaker_open_until = NULL, rate_limited_streak = 0, "
    "refilled_at = now() - interval '1 minute', loved_tokens = 5, loved_refilled_at = now(), "
    "loved_incremental_demand_until = NULL, loved_bulk_demand_until = NULL WHERE id = 1"
)
_SET_STATE = (
    "UPDATE ytm_background_budget SET tokens = :tokens, loved_tokens = :loved_tokens, loved_refilled_at = now(), "
    "refilled_at = now() - make_interval(secs => CAST(:age_seconds AS double precision)), "
    "loved_incremental_demand_until = CASE WHEN CAST(:incremental AS double precision) IS NULL THEN NULL "
    "ELSE now() + make_interval(secs => CAST(:incremental AS double precision)) END, "
    "loved_bulk_demand_until = CASE WHEN CAST(:bulk AS double precision) IS NULL THEN NULL "
    "ELSE now() + make_interval(secs => CAST(:bulk AS double precision)) END, "
    "breaker_open_until = CASE WHEN CAST(:breaker AS double precision) IS NULL THEN NULL "
    "ELSE now() + make_interval(secs => CAST(:breaker AS double precision)) END WHERE id = 1"
)


@pytest.fixture
async def worker_engine(test_db_env: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)

    async def restore() -> None:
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


async def _set_state(
    engine: AsyncEngine,
    *,
    tokens: float,
    loved_tokens: float,
    age_seconds: int = 60,
    incremental: float | None = None,
    bulk: float | None = None,
    breaker: float | None = None,
) -> None:
    """`incremental`/`bulk`/`breaker` son segundos respecto a ahora (negativo = ya caducado); None = sin valor."""
    async with engine.begin() as connection:
        await connection.execute(
            text(_SET_STATE),
            {
                "tokens": tokens,
                "loved_tokens": loved_tokens,
                "age_seconds": age_seconds,
                "incremental": incremental,
                "bulk": bulk,
                "breaker": breaker,
            },
        )


async def _read_row(engine: AsyncEngine):
    async with engine.connect() as connection:
        return (
            await connection.execute(
                text(
                    "SELECT tokens, loved_tokens, "
                    "EXTRACT(EPOCH FROM (loved_incremental_demand_until - now())) AS incremental_in, "
                    "EXTRACT(EPOCH FROM (loved_bulk_demand_until - now())) AS bulk_in "
                    "FROM ytm_background_budget WHERE id = 1"
                )
            )
        ).one()


def _store(engine: AsyncEngine, *, min_interval_seconds: int = _SPACING_DISABLED) -> PostgresYtmBudgetStore:
    return PostgresYtmBudgetStore(
        engine, resolutions_per_hour=_NO_REFILL_PER_HOUR, min_interval_seconds=min_interval_seconds
    )


@pytest.mark.parametrize("klass", _LOVED_CLASSES)
async def test_loved_spends_the_sub_bucket_first(worker_engine: AsyncEngine, klass: ResolutionClass) -> None:
    await _set_state(worker_engine, tokens=10, loved_tokens=3)

    assert (await _store(worker_engine).try_reserve(klass=klass)).granted

    row = await _read_row(worker_engine)
    assert float(row.loved_tokens) == pytest.approx(2, abs=_TOLERANCE)
    assert float(row.tokens) == pytest.approx(10, abs=_TOLERANCE)


@pytest.mark.parametrize("klass", _LOVED_CLASSES)
async def test_loved_with_an_empty_sub_bucket_spends_the_common_bucket(
    worker_engine: AsyncEngine, klass: ResolutionClass
) -> None:
    await _set_state(worker_engine, tokens=10, loved_tokens=0)

    assert (await _store(worker_engine).try_reserve(klass=klass)).granted

    row = await _read_row(worker_engine)
    assert float(row.tokens) == pytest.approx(9, abs=_TOLERANCE)
    assert float(row.loved_tokens) == pytest.approx(0, abs=_TOLERANCE)


async def test_mix_with_an_empty_common_bucket_and_no_stamps_spends_the_sub_bucket(
    worker_engine: AsyncEngine,
) -> None:
    await _set_state(worker_engine, tokens=0, loved_tokens=3)

    assert (await _store(worker_engine).try_reserve(klass=ResolutionClass.MIX)).granted

    row = await _read_row(worker_engine)
    assert float(row.loved_tokens) == pytest.approx(2, abs=_TOLERANCE)


async def test_mix_with_an_empty_common_bucket_is_denied_while_bulk_demand_is_live(
    worker_engine: AsyncEngine,
) -> None:
    await _set_state(worker_engine, tokens=0, loved_tokens=3, bulk=60)

    result = await _store(worker_engine).try_reserve(klass=ResolutionClass.MIX)

    assert result.status is ReserveStatus.DENIED
    assert float((await _read_row(worker_engine)).loved_tokens) == pytest.approx(3, abs=_TOLERANCE)


async def test_mix_spends_the_sub_bucket_once_the_bulk_stamp_has_expired(worker_engine: AsyncEngine) -> None:
    await _set_state(worker_engine, tokens=0, loved_tokens=3, bulk=-1)

    assert (await _store(worker_engine).try_reserve(klass=ResolutionClass.MIX)).granted


async def test_mix_with_common_tokens_ignores_a_bulk_stamp_and_spends_the_common_bucket(
    worker_engine: AsyncEngine,
) -> None:
    await _set_state(worker_engine, tokens=15, loved_tokens=3, bulk=60)

    assert (await _store(worker_engine).try_reserve(klass=ResolutionClass.MIX)).granted

    row = await _read_row(worker_engine)
    assert float(row.tokens) == pytest.approx(14, abs=_TOLERANCE)
    assert float(row.loved_tokens) == pytest.approx(3, abs=_TOLERANCE)


async def test_mix_is_denied_not_spaced_while_incremental_demand_is_live_even_with_tokens(
    worker_engine: AsyncEngine,
) -> None:
    # Espaciado activo y antigüedad de 60 s: lo único que impide la reserva es el sello.
    await _set_state(worker_engine, tokens=20, loved_tokens=5, incremental=60)

    result = await _store(worker_engine, min_interval_seconds=5).try_reserve(klass=ResolutionClass.MIX)

    assert result.status is ReserveStatus.DENIED


@pytest.mark.parametrize("klass", _LOVED_CLASSES)
async def test_loved_is_granted_in_the_same_state_where_mix_is_denied(
    worker_engine: AsyncEngine, klass: ResolutionClass
) -> None:
    await _set_state(worker_engine, tokens=20, loved_tokens=5, incremental=60)

    assert (await _store(worker_engine).try_reserve(klass=klass)).granted


async def test_mix_is_granted_once_the_incremental_stamp_has_expired(worker_engine: AsyncEngine) -> None:
    await _set_state(worker_engine, tokens=20, loved_tokens=5, incremental=-1)

    assert (await _store(worker_engine).try_reserve(klass=ResolutionClass.MIX)).granted


@pytest.mark.parametrize("klass", _LOVED_CLASSES)
async def test_renew_loved_demand_stamps_only_its_own_class(
    worker_engine: AsyncEngine, klass: ResolutionClass
) -> None:
    await _set_state(worker_engine, tokens=20, loved_tokens=5)

    await _store(worker_engine).renew_loved_demand(klass)

    row = await _read_row(worker_engine)
    own, other = (
        (row.incremental_in, row.bulk_in) if klass is ResolutionClass.LOVED_INCREMENTAL else (row.bulk_in, row.incremental_in)
    )
    assert other is None
    assert DEMAND_STAMP_TTL_SECONDS - 10 < float(own) <= DEMAND_STAMP_TTL_SECONDS


async def test_renew_loved_demand_rejects_mix(worker_engine: AsyncEngine) -> None:
    with pytest.raises(ValueError):
        await _store(worker_engine).renew_loved_demand(ResolutionClass.MIX)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (ResolutionClass.LOVED_INCREMENTAL, ResolutionClass.MIX),
        (ResolutionClass.LOVED_BULK, ResolutionClass.MIX),
        (ResolutionClass.MIX, ResolutionClass.LOVED_INCREMENTAL),
        (ResolutionClass.MIX, ResolutionClass.LOVED_BULK),
    ],
)
async def test_spacing_applies_across_classes(
    worker_engine: AsyncEngine, first: ResolutionClass, second: ResolutionClass
) -> None:
    await _set_state(worker_engine, tokens=20, loved_tokens=5)
    store = _store(worker_engine, min_interval_seconds=5)

    assert (await store.try_reserve(klass=first)).granted
    spaced = await store.try_reserve(klass=second)

    assert spaced.status is ReserveStatus.SPACING
    assert 0 < spaced.wait_seconds <= 5


@pytest.mark.parametrize("klass", _ALL_CLASSES)
async def test_open_breaker_denies_every_class(worker_engine: AsyncEngine, klass: ResolutionClass) -> None:
    await _set_state(worker_engine, tokens=20, loved_tokens=5, breaker=600)

    assert (await _store(worker_engine).try_reserve(klass=klass)).status is ReserveStatus.DENIED


async def test_mixed_burst_never_grants_more_than_the_tokens_in_both_buckets(worker_engine: AsyncEngine) -> None:
    await _set_state(worker_engine, tokens=3, loved_tokens=2)
    store = _store(worker_engine)
    classes = [_ALL_CLASSES[index % 3] for index in range(24)]

    results = await asyncio.gather(*(store.try_reserve(klass=klass) for klass in classes))

    assert sum(result.granted for result in results) == 5
    row = await _read_row(worker_engine)
    assert float(row.tokens) >= 0
    assert float(row.loved_tokens) >= 0


# Marca de relleno muy en el futuro: sin acotar el tiempo transcurrido, el relleno saldría negativo y bajaría
# cualquiera de los cubos por debajo de cero (CHECK de la tabla) aunque la reserva cobre del otro.
_FUTURE_REFILL = "interval '1000 hours'"
# Con la marca en el futuro, el espaciado desactivado de `_SPACING_DISABLED` no basta: hay que cubrir esas 1000 h.
_SPACING_DISABLED_FAR_FUTURE = -4_000_000


async def _set_future_refill(engine: AsyncEngine, *, tokens: float, loved_tokens: float, column: str) -> None:
    """Como la carrera de READ COMMITTED: `column` (`refilled_at` o `loved_refilled_at`) queda en el futuro."""
    other = "loved_refilled_at" if column == "refilled_at" else "refilled_at"
    async with engine.begin() as connection:
        await connection.execute(
            text(
                f"UPDATE ytm_background_budget SET tokens = :tokens, loved_tokens = :loved_tokens, "
                f"{column} = now() + {_FUTURE_REFILL}, {other} = now() - interval '1 minute', "
                "loved_incremental_demand_until = NULL, loved_bulk_demand_until = NULL, "
                "breaker_open_until = NULL WHERE id = 1"
            ),
            {"tokens": tokens, "loved_tokens": loved_tokens},
        )


async def test_mix_spending_common_with_loved_refill_mark_in_the_future_does_not_drive_loved_negative(
    worker_engine: AsyncEngine,
) -> None:
    await _set_future_refill(worker_engine, tokens=10, loved_tokens=0.5, column="loved_refilled_at")
    store = _store(worker_engine, min_interval_seconds=_SPACING_DISABLED_FAR_FUTURE)

    result = await store.try_reserve(klass=ResolutionClass.MIX)

    assert result.granted
    row = await _read_row(worker_engine)
    assert float(row.loved_tokens) == pytest.approx(0.5, abs=_TOLERANCE)
    assert float(row.tokens) == pytest.approx(9, abs=_TOLERANCE)


async def test_loved_spending_sub_bucket_with_common_refill_mark_in_the_future_does_not_drive_common_negative(
    worker_engine: AsyncEngine,
) -> None:
    await _set_future_refill(worker_engine, tokens=0.5, loved_tokens=3, column="refilled_at")
    store = _store(worker_engine, min_interval_seconds=_SPACING_DISABLED_FAR_FUTURE)

    result = await store.try_reserve(klass=ResolutionClass.LOVED_BULK)

    assert result.granted
    row = await _read_row(worker_engine)
    assert float(row.tokens) >= 0
    assert float(row.loved_tokens) == pytest.approx(2, abs=_TOLERANCE)
