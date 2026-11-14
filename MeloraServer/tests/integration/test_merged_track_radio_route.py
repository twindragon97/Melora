"""M24d S4a-3, ruta 11: `POST /me/radios` con `entry_kind="track"` y el id de una pista **fusionada**.

Medido antes de tocar: la lectura de la semilla no filtra `merged_into_id`, así que no daba `404`, pero la radio
quedaba sembrada con el artista de la absorbida y `mix.entry_ref` apuntaba a ella (el worker lee de ahí la pista
de entrada). Observable aquí: título (artista semilla) y `entry_ref`. No se comprueba la composición del worker.
"""

from __future__ import annotations

import uuid

from tests.integration.test_artwork_ingest import app_engine, owner_engine, server  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog, make_client  # noqa: F401
from tests.integration.test_radio_request_route import _artist, _linked_user, _post, _run, _track


async def _entry_refs(owner_engine, user_id: uuid.UUID):  # noqa: F811
    return [
        row[0]
        for row in await _run(
            owner_engine,
            "SELECT entry_ref FROM mix WHERE user_id = :u AND kind = 'radio' AND origin = 'on_demand'",
            u=user_id,
        )
    ]


async def _fused_pair(owner_engine):  # noqa: F811
    survivor_artist = await _artist(owner_engine, "Avantasia")
    absorbed_artist = await _artist(owner_engine, "Avantasia Dup")
    survivor = await _track(owner_engine, survivor_artist, "The Scarecrow")
    absorbed = await _track(owner_engine, absorbed_artist, "The Scarecrow dup")
    await _run(owner_engine, "UPDATE track SET merged_into_id = :b WHERE id = :a", a=absorbed, b=survivor)
    return absorbed, survivor


async def test_radio_con_pista_fusionada_se_siembra_con_la_superviviente(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    absorbed, survivor = await _fused_pair(owner_engine)

    response = await _post(client, header, "track", absorbed)

    assert response.status_code == 202, response.text
    assert response.json()["mix"]["title"] == "Avantasia Radio"
    assert await _entry_refs(owner_engine, user) == [survivor]


async def test_radio_sin_fusion_conserva_la_pista_pedida(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "Led Zeppelin")
    track = await _track(owner_engine, artist, "Kashmir")

    response = await _post(client, header, "track", track)

    assert response.status_code == 202, response.text
    assert response.json()["mix"]["title"] == "Led Zeppelin Radio"
    assert await _entry_refs(owner_engine, user) == [track]
