"""M22 T-g (spec `m22-scrobbling.md` §4): el SQL de `PostgresGateStore` contra `melora_ci`.

La fila única `lastfm_instance_state` (`id = 1`) no está en el TRUNCATE de otras pruebas, así que se
restablece con UPDATE antes y después de cada prueba.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from melora.data.engine import create_app_engine, create_worker_engine
from melora.data.migrate import apply_migrations
from melora.entrypoints import cli
from melora.lastfm.gate import STARTUP_CLEARED_REASONS, LastFmGate, StopReason
from melora.lastfm.gate_store import PostgresGateStore
from melora.platform.config import Settings

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

_RESET = text(
    "UPDATE lastfm_instance_state SET stopped_at = NULL, stop_reason = NULL, "
    "rate_limited_until = NULL, consecutive_rate_limits = 0 WHERE id = 1"
)


@pytest.fixture(autouse=True)
async def _clean_state(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with owner.begin() as connection:
        await connection.execute(_RESET)
    yield owner
    async with owner.begin() as connection:
        await connection.execute(_RESET)
    await owner.dispose()


@pytest.fixture
async def owner(_clean_state):
    return _clean_state


@pytest.fixture
async def app_engine(test_db_env: Settings):
    engine = create_app_engine(test_db_env)
    yield engine
    await engine.dispose()


@pytest.fixture
async def worker_engine(test_db_env: Settings):
    engine = create_worker_engine(test_db_env)
    yield engine
    await engine.dispose()


async def _set(owner, **columns) -> None:
    assignments = ", ".join(f"{name} = {value}" for name, value in columns.items())
    async with owner.begin() as connection:
        await connection.execute(text(f"UPDATE lastfm_instance_state SET {assignments} WHERE id = 1"))


async def _row(owner):
    async with owner.connect() as connection:
        return (
            await connection.execute(
                text(
                    "SELECT stop_reason, stopped_at, consecutive_rate_limits, rate_limited_until, "
                    "EXTRACT(epoch FROM rate_limited_until - now()) AS wait "
                    "FROM lastfm_instance_state WHERE id = 1"
                )
            )
        ).mappings().one()


def _wait(seconds: float):
    return lambda count: seconds


# --- 1. sondas simultáneas ----------------------------------------------------------------------


async def test_dos_sondas_a_la_vez_dan_true_a_una_sola(test_db_env: Settings, owner) -> None:
    await _set(owner, rate_limited_until="now() - interval '1 minute'", consecutive_rate_limits=1)
    engines = [create_app_engine(test_db_env), create_app_engine(test_db_env)]
    try:
        results = await asyncio.gather(
            *(PostgresGateStore(engine).reserve_probe(_wait(60)) for engine in engines)
        )
    finally:
        for engine in engines:
            await engine.dispose()
    assert sorted(results) == [False, True]
    assert 0 < float((await _row(owner))["wait"]) <= 60


async def test_sonda_sin_plazo_vencido_no_se_concede_a_nadie(
    test_db_env: Settings, owner
) -> None:
    await _set(owner, rate_limited_until="now() + interval '10 minutes'", consecutive_rate_limits=1)
    engines = [create_app_engine(test_db_env), create_app_engine(test_db_env)]
    try:
        results = await asyncio.gather(
            *(PostgresGateStore(engine).reserve_probe(_wait(60)) for engine in engines)
        )
    finally:
        for engine in engines:
            await engine.dispose()
    assert results == [False, False]
    assert float((await _row(owner))["wait"]) > 500


# --- 2. record_rate_limit -----------------------------------------------------------------------


async def test_rate_limit_con_plazo_nulo_lo_fija(app_engine, owner) -> None:
    await PostgresGateStore(app_engine).record_rate_limit(_wait(120))
    row = await _row(owner)
    assert row["consecutive_rate_limits"] == 1
    assert 100 < float(row["wait"]) <= 120


async def test_rate_limit_no_acorta_un_plazo_mas_largo(app_engine, owner) -> None:
    await _set(owner, rate_limited_until="now() + interval '1 hour'", consecutive_rate_limits=3)
    await PostgresGateStore(app_engine).record_rate_limit(_wait(60))
    row = await _row(owner)
    assert row["consecutive_rate_limits"] == 4
    assert float(row["wait"]) > 3000


async def test_29_rate_limit_concurrentes_no_pierden_incrementos(test_db_env: Settings, owner) -> None:
    engine = create_app_engine(test_db_env)
    try:
        store = PostgresGateStore(engine)
        await asyncio.gather(*(store.record_rate_limit(_wait(30)) for _ in range(29)))
    finally:
        await engine.dispose()
    assert (await _row(owner))["consecutive_rate_limits"] == 29


# --- 3. record_stop -----------------------------------------------------------------------------


async def test_record_stop_no_degrada_suspended_y_cumple_el_check(app_engine, owner) -> None:
    store = PostgresGateStore(app_engine)
    await store.record_stop(StopReason.INVALID_KEY)
    row = await _row(owner)
    assert row["stop_reason"] == "invalid_key" and row["stopped_at"] is not None

    await store.record_stop(StopReason.SUSPENDED)
    assert (await _row(owner))["stop_reason"] == "suspended"

    await store.record_stop(StopReason.BAD_SIGNATURE)
    row = await _row(owner)
    assert row["stop_reason"] == "suspended" and row["stopped_at"] is not None


# --- 4. clear_stops -----------------------------------------------------------------------------


async def test_clear_stops_con_lista_levanta_solo_las_razones_dadas(app_engine, owner) -> None:
    store = PostgresGateStore(app_engine)
    await _set(owner, stop_reason="'suspended'", stopped_at="now()")
    assert await store.clear_stops(STARTUP_CLEARED_REASONS) is False
    assert (await _row(owner))["stop_reason"] == "suspended"

    assert await store.clear_stops((StopReason.SUSPENDED,)) is True
    row = await _row(owner)
    assert row["stop_reason"] is None and row["stopped_at"] is None
    assert await store.clear_stops((StopReason.SUSPENDED,)) is False


# --- 5. permisos --------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["app", "worker"])
async def test_cada_rol_opera_la_fila_con_su_motor(
    role: str, app_engine, worker_engine, owner
) -> None:
    store = PostgresGateStore(app_engine if role == "app" else worker_engine)
    await store.record_stop(StopReason.BAD_SIGNATURE)
    assert (await store.read_state()).stop_reason is StopReason.BAD_SIGNATURE
    assert await store.clear_stops((StopReason.BAD_SIGNATURE,)) is True
    await store.record_rate_limit(_wait(30))
    assert (await store.read_state()).consecutive_rate_limits == 1
    await _set(owner, rate_limited_until="now() - interval '1 second'")
    assert await store.reserve_probe(_wait(30)) is True
    await store.close_breaker()
    state = await store.read_state()
    assert state.rate_limited_until is None and state.consecutive_rate_limits == 0


# --- 6. CLI -------------------------------------------------------------------------------------


async def _clear_stop_cli() -> int:
    return await asyncio.to_thread(cli.main, ["lastfm", "clear-stop"])


async def test_cli_clear_stop_levanta_suspended(owner, test_db_env: Settings) -> None:
    await _set(owner, stop_reason="'suspended'", stopped_at="now()")
    assert await _clear_stop_cli() == 0
    assert (await _row(owner))["stop_reason"] is None


async def test_cli_clear_stop_no_toca_invalid_key_ni_sin_parada(owner, test_db_env: Settings) -> None:
    await _set(owner, stop_reason="'invalid_key'", stopped_at="now()")
    assert await _clear_stop_cli() == 0
    assert (await _row(owner))["stop_reason"] == "invalid_key"

    await _set(owner, stop_reason="NULL", stopped_at="NULL")
    assert await _clear_stop_cli() == 0
    assert (await _row(owner))["stop_reason"] is None


# --- 7. arranque --------------------------------------------------------------------------------


@pytest.mark.parametrize("reason", ["invalid_key", "bad_signature"])
async def test_arranque_limpia_invalid_key_y_bad_signature(reason: str, app_engine, owner) -> None:
    gate = LastFmGate(PostgresGateStore(app_engine), base_seconds=1, max_seconds=10)
    await _set(owner, stop_reason=f"'{reason}'", stopped_at="now()")
    assert await gate.clear_startup_stops() is True
    assert (await _row(owner))["stop_reason"] is None


async def test_arranque_no_limpia_suspended(app_engine, owner) -> None:
    gate = LastFmGate(PostgresGateStore(app_engine), base_seconds=1, max_seconds=10)
    await _set(owner, stop_reason="'suspended'", stopped_at="now()")
    assert await gate.clear_startup_stops() is False
    assert (await _row(owner))["stop_reason"] == "suspended"


async def test_check_de_parada_rechaza_una_mitad(owner) -> None:
    with pytest.raises(DBAPIError):
        await _set(owner, stop_reason="'suspended'", stopped_at="NULL")
