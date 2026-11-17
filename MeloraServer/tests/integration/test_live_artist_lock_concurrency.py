"""S10b (M24d-2): el bloqueo de `lock_live_artist_id` se ejerce de verdad, con dos conexiones.

La conexion A (propietario) retiene `FOR UPDATE` sobre el artista, que es lo que hara el merge de artistas (S11a,
aun no existe). La conexion B (rol del worker) llama al ayudante. La espera es en un solo sentido (A retiene y no
pide nada), para que el vencimiento sea `55P03` y no un `40P01` de deadlock.

Sin `FOR KEY SHARE` en `_LOCK_ARTISTS` la consulta no espera a nadie y `test_espera_al_merge...` se pone roja.
"""

from __future__ import annotations

import asyncio
import time

import pytest
from sqlalchemy import text

from melora.platform.config import Settings
from melora.platform.live_artist import ArtistsBusyError, lock_live_artist_id
from tests.integration.seed_merged_artist import sembrar, sembrar_forma_post_merge
from tests.integration.seed_playback import motor_propietario
from tests.integration.test_musicbrainz_t7 import engine  # noqa: F401  (fixture)


# Plazo duro: el tope es `lock_timeout` (2 s). Si una regresion lo perdiera, la espera seria indefinida y la prueba
# se colgaria; con el plazo sale como fallo (`TimeoutError`).
_PLAZO_ESPERA_S = 10.0


async def _artista_vivo(settings: Settings):
    mundo = {}

    async def fill(connection) -> None:
        mundo["par"] = await sembrar_forma_post_merge(connection)

    await sembrar(settings, fill)
    return mundo["par"].superviviente


async def test_espera_al_merge_y_vence_con_artists_busy(test_db_env: Settings, engine) -> None:
    artista = await _artista_vivo(test_db_env)
    owner = motor_propietario(test_db_env)
    try:
        async with owner.connect() as retenedora:
            transaccion = await retenedora.begin()
            try:
                await retenedora.execute(
                    text("SELECT id FROM artist WHERE id = :id FOR UPDATE"), {"id": artista}
                )
                started = time.monotonic()
                async with engine.connect() as esperadora:
                    async with esperadora.begin():
                        with pytest.raises(ArtistsBusyError):
                            await asyncio.wait_for(
                                lock_live_artist_id(esperadora, artista), timeout=_PLAZO_ESPERA_S
                            )
                elapsed = time.monotonic() - started
            finally:
                await transaccion.rollback()
        assert elapsed >= 1.5, f"no espero al merge: {elapsed:.2f}s"
    finally:
        await owner.dispose()


async def test_sin_merge_en_curso_no_espera_y_devuelve_el_vivo(
    test_db_env: Settings, engine
) -> None:
    artista = await _artista_vivo(test_db_env)
    started = time.monotonic()
    async with engine.begin() as connection:
        assert await lock_live_artist_id(connection, artista) == artista
    assert time.monotonic() - started < 1.0


async def test_lock_timeout_vuelve_a_su_valor_tras_bloquear(test_db_env: Settings, engine) -> None:
    artista = await _artista_vivo(test_db_env)
    async with engine.begin() as connection:
        antes = await connection.scalar(text("SELECT current_setting('lock_timeout')"))
        await lock_live_artist_id(connection, artista)
        despues = await connection.scalar(text("SELECT current_setting('lock_timeout')"))
    assert despues == antes
    assert despues != "2s"
