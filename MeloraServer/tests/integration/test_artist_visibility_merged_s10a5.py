"""S10a-5 (M24d-2): un artista fusionado no es visible, y el canal de uno redirigido da el vivo.

Se usa `sembrar_forma_52` y no la forma post-merge: con la segunda el absorbido ya es
invisible por no tener `track_artist`, y la prueba seguiria verde sin la condicion
`merged_into_id IS NULL`. En la forma §52 el absorbido conserva su pista y su audio, asi
que el unico que lo oculta es el filtro.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text

from melora.catalog.artist_identity import resolve_catalog_artists
from melora.catalog.artist_visibility import artist_visible_sql
from melora.catalog.queries import load_visible_artist_summaries
from melora.interfaces.http.local_catalog_search import search_local_artists
from melora.platform.config import Settings
from tests.integration.seed_merged_artist import (
    insertar_artista,
    insertar_pista_de,
    insertar_referencia,
    sembrar,
    sembrar_forma_52,
)
from tests.integration.seed_playback import motor_propietario
from tests.integration.test_external_pages_route import (
    _migrated,  # noqa: F401  (fixture autouse)
)


async def _visibles(settings: Settings, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    engine = motor_propietario(settings)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(f"SELECT a.id FROM artist a WHERE a.id = ANY(:ids) AND {artist_visible_sql('a')}"),
                {"ids": ids},
            )
            return {fila[0] for fila in result}
    finally:
        await engine.dispose()


async def test_forma_52_oculta_al_absorbido_y_deja_al_superviviente_y_al_normal(
    test_db_env: Settings,
) -> None:
    mundo = {}

    async def fill(connection) -> None:
        mundo["par"] = await sembrar_forma_52(connection)
        normal = await insertar_artista(connection, "Artista normal")
        await insertar_pista_de(connection, normal, "Pista normal")
        mundo["normal"] = normal

    await sembrar(test_db_env, fill)
    par, normal = mundo["par"], mundo["normal"]

    visibles = await _visibles(test_db_env, [par.absorbido, par.superviviente, normal])

    assert visibles == {par.superviviente, normal}


async def test_forma_52_el_absorbido_no_sale_en_resumenes_ni_en_busqueda_local(
    test_db_env: Settings,
) -> None:
    mundo = {}

    async def fill(connection) -> None:
        mundo["par"] = await sembrar_forma_52(connection)

    await sembrar(test_db_env, fill)
    par = mundo["par"]

    engine = motor_propietario(test_db_env)
    try:
        async with engine.connect() as connection:
            resumenes = await load_visible_artist_summaries(
                connection, [par.absorbido, par.superviviente]
            )
            encontrados = await search_local_artists(connection, query="artista", limit=10)
    finally:
        await engine.dispose()

    assert set(resumenes) == {par.superviviente}
    assert {a.id for a in encontrados} == {par.superviviente}


async def test_canal_de_un_artista_redirigido_devuelve_el_vivo(test_db_env: Settings) -> None:
    mundo = {}

    async def fill(connection) -> None:
        par = await sembrar_forma_52(connection)
        await insertar_referencia(connection, par.absorbido, "UCredirigidoAAAAAAAAAAAA")
        mundo["par"] = par

    await sembrar(test_db_env, fill)
    par = mundo["par"]

    engine = motor_propietario(test_db_env)
    try:
        async with engine.connect() as connection:
            resuelto = await resolve_catalog_artists(connection, ["UCredirigidoAAAAAAAAAAAA"])
    finally:
        await engine.dispose()

    assert resuelto == {"UCredirigidoAAAAAAAAAAAA": par.superviviente}
