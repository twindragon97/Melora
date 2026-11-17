"""S10a-1 (M24d-2): `resolve_live_artist_id(s)` y la ruta 1 `GET /artists/{id}` contra `melora_ci`."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from melora.catalog.artist_identity import resolve_live_artist_id, resolve_live_artist_ids
from melora.platform.config import Settings
from melora.platform.errors import DatabaseUnavailableError
from tests.integration.seed_merged_artist import (
    insertar_artista,
    insertar_pista_de,
    insertar_referencia,
    sembrar,
    sembrar_forma_post_merge,
)
from tests.integration.seed_playback import motor_propietario
from tests.integration.test_artist_identity_pages_i2 import _app, _FakeProvider, _get
from tests.integration.test_external_pages_route import (
    _migrated,  # noqa: F401  (fixture autouse)
    _session,
)


async def _resolver(settings: Settings, llamada):
    engine = motor_propietario(settings)
    try:
        async with engine.connect() as connection:
            return await llamada(connection)
    finally:
        await engine.dispose()


async def _cadena(settings: Settings, longitud: int) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []

    async def fill(connection) -> None:
        for n in range(longitud):
            ids.append(await insertar_artista(connection, f"Cadena {n}"))
        for anterior, siguiente in zip(ids, ids[1:]):
            await connection.execute(
                text("UPDATE artist SET merged_into_id = :b WHERE id = :a"),
                {"a": anterior, "b": siguiente},
            )

    await sembrar(settings, fill)
    return ids


async def test_resolver_un_salto(test_db_env: Settings) -> None:
    a, b = await _cadena(test_db_env, 2)
    assert await _resolver(test_db_env, lambda c: resolve_live_artist_id(c, a)) == b


async def test_resolver_sigue_la_cadena_hasta_el_final(test_db_env: Settings) -> None:
    a, _, c = await _cadena(test_db_env, 3)
    assert await _resolver(test_db_env, lambda con: resolve_live_artist_id(con, a)) == c


async def test_resolver_devuelve_igual_un_id_sin_fusionar_o_inexistente(
    test_db_env: Settings,
) -> None:
    (vivo,) = await _cadena(test_db_env, 1)
    fantasma = uuid.uuid4()
    assert await _resolver(test_db_env, lambda c: resolve_live_artist_id(c, vivo)) == vivo
    assert await _resolver(test_db_env, lambda c: resolve_live_artist_id(c, fantasma)) == fantasma


async def test_resolver_lote_mezcla_fusionados_y_no(test_db_env: Settings) -> None:
    a, b, c = await _cadena(test_db_env, 3)
    (suelto,) = await _cadena(test_db_env, 1)
    resuelto = await _resolver(
        test_db_env, lambda con: resolve_live_artist_ids(con, [a, b, c, suelto])
    )
    assert resuelto == {a: c, b: c, c: c, suelto: suelto}


async def test_resolver_ciclo_falla_explicito(test_db_env: Settings) -> None:
    a, b = await _cadena(test_db_env, 2)

    async def cerrar(connection) -> None:
        # El CHECK sólo prohíbe el autociclo; un ciclo de dos pasa y es dato corrupto.
        await connection.execute(
            text("UPDATE artist SET merged_into_id = :a WHERE id = :b"), {"a": a, "b": b}
        )

    await sembrar(test_db_env, cerrar)
    with pytest.raises(DatabaseUnavailableError):
        await _resolver(test_db_env, lambda c: resolve_live_artist_id(c, a))
    with pytest.raises(DatabaseUnavailableError):
        await _resolver(test_db_env, lambda c: resolve_live_artist_ids(c, [a]))


# --- Ruta 1 -------------------------------------------------------------------


async def _mundo(settings: Settings):
    app = _app(_FakeProvider())
    user_id, headers = await _session(settings, app)
    mundo = {}

    async def fill(connection) -> None:
        mundo["par"] = await sembrar_forma_post_merge(
            connection, canal="UC" + "b" * 22, seguido_por=user_id
        )

    await sembrar(settings, fill)
    return app, headers, mundo["par"]


async def test_ruta_con_id_fusionado_da_200_con_b_y_redirected_from(
    test_db_env: Settings,
) -> None:
    app, headers, par = await _mundo(test_db_env)

    respuesta = await _get(app, headers, f"/api/v1/artists/{par.absorbido}")

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["id"] == str(par.superviviente)
    assert cuerpo["redirected_from"] == str(par.absorbido)
    assert cuerpo["user_state"]["is_followed"] is True


async def test_ruta_sin_fusionar_no_trae_la_clave(test_db_env: Settings) -> None:
    app, headers, par = await _mundo(test_db_env)

    respuesta = await _get(app, headers, f"/api/v1/artists/{par.superviviente}")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()

    assert cuerpo["id"] == str(par.superviviente)
    assert "redirected_from" not in cuerpo


async def test_ruta_no_mezcla_datos_de_a_y_de_b(test_db_env: Settings) -> None:
    app, headers, par = await _mundo(test_db_env)

    async def ensuciar_a(connection) -> None:
        # Restos de A que una lectura con el id pedido dejaria ver.
        await insertar_referencia(connection, par.absorbido, "UC" + "a" * 22)
        await insertar_pista_de(connection, par.absorbido, "Resto de A")

    await sembrar(test_db_env, ensuciar_a)

    cuerpo = (await _get(app, headers, f"/api/v1/artists/{par.absorbido}")).json()

    assert cuerpo["youtube_music_browse_id"] == "UC" + "b" * 22
    assert cuerpo["user_state"]["is_followed"] is True
    ids = [fila["track_id"] for fila in cuerpo["on_your_server"]["tracks"]]
    assert ids == [str(par.pista)]
    assert cuerpo["on_your_server"]["total_tracks"] == 1


async def test_ruta_trae_la_caratula_del_superviviente(test_db_env: Settings) -> None:
    """El sexto sitio del id: `load_artwork(artist_ids=...)`.

    La siembra de `_mundo` no crea carátulas, y `RequestArtwork.artist_artwork`
    devuelve el objeto de quien este en el mapa: hace falta una carátula real en B
    para que usar el id pedido (A, sin carátula) se note.
    """
    app, headers, par = await _mundo(test_db_env)
    caratula = uuid.uuid4()

    async def sembrar_caratula(connection) -> None:
        await connection.execute(
            text(
                "INSERT INTO artwork (id, kind, state, content_hash) "
                "VALUES (:id, 'cover', 'available', :h)"
            ),
            {"id": caratula, "h": uuid.uuid4().hex * 2},
        )
        await connection.execute(
            text("UPDATE artist SET artwork_id = :c WHERE id = :b"),
            {"c": caratula, "b": par.superviviente},
        )

    await sembrar(test_db_env, sembrar_caratula)

    cuerpo = (await _get(app, headers, f"/api/v1/artists/{par.absorbido}")).json()

    assert cuerpo["artwork"]["artwork_id"] == str(caratula)
    assert cuerpo["artwork"]["state"] == "available"


async def test_la_redireccion_no_anade_claves_salvo_redirected_from(
    test_db_env: Settings,
) -> None:
    """§2.6: la respuesta redirigida y la directa tienen las mismas claves, salvo la nueva."""
    app, headers, par = await _mundo(test_db_env)

    redirigida = (await _get(app, headers, f"/api/v1/artists/{par.absorbido}")).json()
    directa = (await _get(app, headers, f"/api/v1/artists/{par.superviviente}")).json()

    assert set(redirigida) - {"redirected_from"} == set(directa)
    assert set(redirigida["user_state"]) == set(directa["user_state"])
    assert set(redirigida["on_your_server"]) == set(directa["on_your_server"])


async def test_cadena_mas_larga_que_el_techo_falla_explicito(test_db_env: Settings) -> None:
    """21 saltos: las dos formas lanzan. No se prueba el borde 18/19 (docs/improvements.md §53)."""
    ids = await _cadena(test_db_env, 22)
    with pytest.raises(DatabaseUnavailableError):
        await _resolver(test_db_env, lambda c: resolve_live_artist_id(c, ids[0]))
    with pytest.raises(DatabaseUnavailableError):
        await _resolver(test_db_env, lambda c: resolve_live_artist_ids(c, [ids[0]]))


async def test_ruta_con_ciclo_da_503_y_deja_el_id_en_el_log(
    test_db_env: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Un ciclo no se confunde con una caida de base: el 503 de siempre, pero con el mensaje en el log."""
    app, headers, _ = await _mundo(test_db_env)
    a, b = await _cadena(test_db_env, 2)

    async def cerrar(connection) -> None:
        await connection.execute(
            text("UPDATE artist SET merged_into_id = :a WHERE id = :b"), {"a": a, "b": b}
        )

    await sembrar(test_db_env, cerrar)
    with caplog.at_level("ERROR"):
        respuesta = await _get(app, headers, f"/api/v1/artists/{a}")

    assert respuesta.status_code == 503
    assert str(a) in caplog.text or str(b) in caplog.text, caplog.text
