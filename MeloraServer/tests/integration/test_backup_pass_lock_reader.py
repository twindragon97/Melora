"""M25 P7: el lector de «esta tomada la clave 15?» contra una base real.

Lo que importa es que lo vea **otra conexion** (otra replica) y que **no** tome la clave.
"""

from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.advisory_lock import backup_pass_lock_is_held, try_hold_backup_pass_lock
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def engines(test_db_env: Settings):
    holder = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    reader = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        yield holder, reader
    finally:
        await holder.dispose()
        await reader.dispose()


async def test_sin_nadie_devuelve_false(engines) -> None:
    _, reader = engines
    assert await backup_pass_lock_is_held(reader) is False


async def test_tomada_desde_otra_conexion_devuelve_true_y_al_soltar_false(engines) -> None:
    holder, reader = engines
    async with try_hold_backup_pass_lock(holder) as connection:
        assert connection is not None
        assert await backup_pass_lock_is_held(reader) is True
    assert await backup_pass_lock_is_held(reader) is False


async def test_tomada_desde_otra_base_del_cluster_no_cuenta(test_db_env: Settings) -> None:
    # Los cerrojos consultivos son por base, pero pg_locks es del cluster: sin el filtro
    # por `database`, un cerrojo tomado en otra base se leeria como «tomada» y un
    # `in_progress` falso taparia un `failed`. Tomar un cerrojo no escribe en esa base.
    other_name = "melora_e_ci" if test_db_env.db_name != "melora_e_ci" else "melora_d_ci"
    other_settings = dataclasses.replace(test_db_env, db_name=other_name)
    holder = create_async_engine(other_settings.app_database_url, poolclass=NullPool)
    reader = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with try_hold_backup_pass_lock(holder) as connection:
            assert connection is not None
            held_in_other = await holder.connect()
            try:
                current = (await held_in_other.execute(text("SELECT current_database()"))).scalar_one()
            finally:
                await held_in_other.close()
            assert current == other_name
            assert await backup_pass_lock_is_held(reader) is False
    finally:
        await holder.dispose()
        await reader.dispose()


async def test_el_lector_no_toma_la_clave(test_db_env: Settings) -> None:
    # Motores con pool: un cerrojo de sesion tomado por el lector sobreviviria en la
    # conexion devuelta al pool, y la pasada real ya no podria tomarlo.
    reader = create_async_engine(test_db_env.app_database_url)
    holder = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        assert await backup_pass_lock_is_held(reader) is False
        assert await backup_pass_lock_is_held(reader) is False
        async with try_hold_backup_pass_lock(holder) as connection:
            assert connection is not None
    finally:
        await reader.dispose()
        await holder.dispose()
