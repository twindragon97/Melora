"""S10b-2c (M24d-2): `artist_identity` devuelve y escribe sobre el artista **vivo**.

El bloqueo en si ya esta probado en `test_live_artist_lock_concurrency.py`; aqui solo se comprueba que
`resolve_artist_for_insert` (camino `known`) y `record_ref_for_artist` pasan por el ayudante. La forma
sembrada es la de la carrera anterior a 0074: el canal sigue colgado del absorbido.

El camino `winner` de `resolve_artist_for_insert` NO se prueba: solo se alcanza si otra transaccion
inserta la referencia entre la lectura y el INSERT, es decir, con una carrera real (I6).
"""

from __future__ import annotations

import uuid

from sqlalchemy import text

from melora.catalog.artist_identity import (
    RefOutcome,
    record_ref_for_artist,
    resolve_artist_for_insert,
)
from melora.platform.config import Settings
from tests.integration.seed_merged_artist import (
    ArtistasFusionados,
    insertar_artista,
    insertar_referencia,
    sembrar,
    sembrar_forma_post_merge,
)
from tests.integration.seed_playback import motor_propietario
from tests.integration.test_musicbrainz_t7 import _migrated  # noqa: F401  (fixture)


async def _mundo(settings: Settings, canal: str | None) -> ArtistasFusionados:
    mundo: dict[str, ArtistasFusionados] = {}

    async def fill(connection) -> None:
        par = await sembrar_forma_post_merge(connection)
        if canal is not None:
            await insertar_referencia(connection, par.absorbido, canal)
        mundo["par"] = par

    await sembrar(settings, fill)
    return mundo["par"]


async def _refs_de_canal(settings: Settings, canal: str) -> list[uuid.UUID]:
    engine = motor_propietario(settings)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT artist_id FROM artist_provider_ref "
                    "WHERE provider = 'youtube_music' AND external_id = :c"
                ),
                {"c": canal},
            )
            return [row.artist_id for row in result]
    finally:
        await engine.dispose()


async def _resolver(settings: Settings, canal: str) -> uuid.UUID:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            return await resolve_artist_for_insert(
                connection,
                youtube_music_id=canal,
                artist_name="Nombre",
                artist_name_normalized="nombre",
                normalizer_version=1,
            )
    finally:
        await engine.dispose()


async def _registrar(settings: Settings, artist_id: uuid.UUID, canal: str) -> RefOutcome:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            return await record_ref_for_artist(connection, artist_id=artist_id, channel_id=canal)
    finally:
        await engine.dispose()


async def test_resolve_con_canal_del_absorbido_devuelve_el_superviviente(
    test_db_env: Settings,
) -> None:
    canal = f"UC{uuid.uuid4().hex}"
    par = await _mundo(test_db_env, canal)

    assert await _resolver(test_db_env, canal) == par.superviviente


async def test_resolve_con_canal_de_artista_vivo_lo_devuelve_tal_cual(
    test_db_env: Settings,
) -> None:
    canal = f"UC{uuid.uuid4().hex}"
    vivo: dict[str, uuid.UUID] = {}

    async def fill(connection) -> None:
        vivo["id"] = await insertar_artista(connection, "Sin fusionar")
        await insertar_referencia(connection, vivo["id"], canal)

    await sembrar(test_db_env, fill)

    assert await _resolver(test_db_env, canal) == vivo["id"]


async def test_record_ref_con_el_absorbido_escribe_sobre_el_superviviente(
    test_db_env: Settings,
) -> None:
    par = await _mundo(test_db_env, None)
    canal = f"UC{uuid.uuid4().hex}"

    outcome = await _registrar(test_db_env, par.absorbido, canal)

    assert outcome is RefOutcome.INSERTED
    assert await _refs_de_canal(test_db_env, canal) == [par.superviviente]


async def test_record_ref_con_artista_sin_fusionar_escribe_sobre_el(
    test_db_env: Settings,
) -> None:
    vivo: dict[str, uuid.UUID] = {}

    async def fill(connection) -> None:
        vivo["id"] = await insertar_artista(connection, "Sin fusionar")

    await sembrar(test_db_env, fill)
    canal = f"UC{uuid.uuid4().hex}"

    outcome = await _registrar(test_db_env, vivo["id"], canal)

    assert outcome is RefOutcome.INSERTED
    assert await _refs_de_canal(test_db_env, canal) == [vivo["id"]]
