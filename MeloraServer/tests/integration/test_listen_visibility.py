"""Visibilidad de M8 (escuchas, historial y Recently played) contra PostgreSQL real.

Una pista sin audio y sin solicitud viva del usuario (D-150) y un artista oculto
(ADR-0020 §3.1.2) responden como si no existieran; el historial, en cambio, es
del usuario y no se reescribe cuando el catalogo cambia.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.virtual_artwork_shape import assert_pending_virtual_artwork
from tests.integration.seed_playback import insertar_asset, enlazar
from tests.integration.test_history_routes import (
    _HISTORY,
    _RECENT,
    World,
    _ago,
    _client,
    _login,
)

_POST = "/api/v1/me/listens"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def world(test_db_env: Settings):
    seeded = World(test_db_env)
    yield seeded
    async with seeded.engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM track_artist WHERE track_id = ANY(:t)"), {"t": seeded.track_ids}
        )
    await seeded.cleanup()


async def _with_audio(world: World, track_id: uuid.UUID, state: str = "available") -> uuid.UUID:
    async with world.engine.begin() as connection:
        asset = await insertar_asset(connection, state=state)
        await enlazar(
            connection, track_id, asset, is_primary=True, bound_at=datetime.now(timezone.utc)
        )
    return asset


async def _credit(world: World, track_id: uuid.UUID) -> None:
    """`track_artist` es lo que mira la regla de artistas; `insertar_pista` no lo escribe."""
    artist = await _artist_of(world, track_id)
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO track_artist (track_id, artist_id, role, position) "
                "VALUES (:t, :a, 'primary', 0)"
            ),
            {"t": track_id, "a": artist},
        )


async def _set_asset_state(world: World, asset_id: uuid.UUID, state: str) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE audio_asset SET state = :s WHERE id = :a"), {"s": state, "a": asset_id}
        )


async def _artist_of(world: World, track_id: uuid.UUID) -> uuid.UUID:
    async with world.engine.connect() as connection:
        return (
            await connection.execute(
                text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_id}
            )
        ).scalar_one()


async def _rename_artist(world: World, artist_id: uuid.UUID, name: str) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE artist SET name = :n, name_normalized = :n WHERE id = :a"),
            {"n": name, "a": artist_id},
        )


async def _listen_rows(world: World, user_id: uuid.UUID):
    async with world.engine.connect() as connection:
        return (
            await connection.execute(
                text(
                    "SELECT track_id, context_kind, context_artist_id FROM listen "
                    "WHERE user_id = :u"
                ),
                {"u": user_id},
            )
        ).all()


def _body(track_id, context=None) -> dict:
    item = {
        "client_listen_id": str(uuid.uuid4()),
        "track_id": str(track_id),
        "started_at": _ago(minutes=10).isoformat(),
        "played_ms": 200000,
        "duration_ms": 200000,
    }
    if context is not None:
        item["context"] = context
    return {"items": [item]}


async def _post(client: httpx.AsyncClient, headers, body) -> dict:
    response = await client.post(_POST, json=body, headers=headers)
    assert response.status_code == 200
    return response.json()["results"][0]


async def test_pista_sin_audio_de_otro_usuario_es_unknown_track_como_un_uuid_inexistente(
    world: World,
) -> None:
    sin_audio = await world.track()
    con_solicitud = await world.track()
    con_audio = await world.track()
    await _with_audio(world, con_audio)
    async with _client() as client:
        a_id, a = await _login(world, client)
        b_id, b = await _login(world, client)
        await world.job_downloading(con_solicitud, b_id)

        oculta = await _post(client, a, _body(sin_audio))
        inexistente = await _post(client, a, _body(uuid.uuid4()))
        ajena = await _post(client, a, _body(con_solicitud))  # la solicitud es de b
        propia = await _post(client, b, _body(con_solicitud))
        disponible = await _post(client, a, _body(con_audio))

    rechazo = {"status": "rejected", "reason": "unknown_track"}
    assert {k: v for k, v in oculta.items() if k != "client_listen_id"} == rechazo
    assert {k: v for k, v in inexistente.items() if k != "client_listen_id"} == rechazo
    assert ajena["status"] == "rejected" and ajena["reason"] == "unknown_track"
    assert propia["status"] == "recorded"
    assert disponible["status"] == "recorded"
    assert sorted(str(r[0]) for r in await _listen_rows(world, a_id)) == [str(con_audio)]
    assert [str(r[0]) for r in await _listen_rows(world, b_id)] == [str(con_solicitud)]


async def test_contexto_de_artista_oculto_se_guarda_como_other_y_no_sale_en_recently_played(
    world: World,
) -> None:
    pista_visible = await world.track()
    await _with_audio(world, pista_visible)
    album = await world.album(pista_visible)
    oculta = await world.track()  # su artista no tiene audio ni album_track
    oculto = await _artist_of(world, oculta)
    await _rename_artist(world, oculto, "Zxq-Artista-Oculto")
    async with _client() as client:
        user_id, headers = await _login(world, client)
        result = await _post(
            client, headers, _body(pista_visible, {"kind": "artist", "id": str(oculto)})
        )
        recent = await client.get(_RECENT, headers=headers)

    assert result["status"] == "recorded"
    rows = await _listen_rows(world, user_id)
    assert [(r[1], r[2]) for r in rows] == [("other", None)]
    assert "Zxq-Artista-Oculto" not in recent.text
    assert str(oculto) not in recent.text
    # `other` cae al album de la pista, no al artista oculto.
    assert [(i["kind"], i["album"]["id"]) for i in recent.json()["items"]] == [
        ("album", str(album))
    ]


async def test_artista_que_deja_de_ser_visible_sale_del_estante_pero_no_del_historial(
    world: World,
) -> None:
    track = await world.track()
    asset = await _with_audio(world, track)
    await _credit(world, track)
    artist = await _artist_of(world, track)
    async with _client() as client:
        user_id, headers = await _login(world, client)
        listen_id = await world.listen(user_id, track, _ago(minutes=5), artist_id=artist)
        antes = await client.get(_RECENT, headers=headers)
        await _set_asset_state(world, asset, "missing")
        despues = await client.get(_RECENT, headers=headers)
        historial = await client.get(_HISTORY, headers=headers)

    assert [i["artist"]["id"] for i in antes.json()["items"]] == [str(artist)]
    assert despues.status_code == 200 and despues.json() == {"items": []}
    assert [i["listen_id"] for i in historial.json()["items"]] == [str(listen_id)]


async def test_artista_visible_y_album_traen_su_forma_completa(world: World) -> None:
    track = await world.track()
    await _with_audio(world, track)
    await _credit(world, track)
    artist = await _artist_of(world, track)
    album = await world.album(track)
    await _rename_artist(world, artist, "Visible-Artista")
    async with _client() as client:
        user_id, headers = await _login(world, client)
        await world.listen(user_id, track, _ago(minutes=5), artist_id=artist)
        await world.listen(user_id, track, _ago(minutes=2), album_id=album)
        recent = await client.get(_RECENT, headers=headers)

    items = {i["kind"]: i for i in recent.json()["items"]}
    shown_artist = items["artist"]["artist"]
    assert_pending_virtual_artwork(shown_artist.pop("artwork"))
    assert shown_artist == {
        "id": str(artist),
        "name": "Visible-Artista",
        "disambiguation": None,
    }
    assert items["album"]["album"]["artist"] == {"id": str(artist), "name": "Visible-Artista"}


async def test_el_historial_sigue_mostrando_una_pista_que_perdio_el_audio(world: World) -> None:
    track = await world.track()
    asset = await _with_audio(world, track)
    async with _client() as client:
        user_id, headers = await _login(world, client)
        listen_id = await world.listen(user_id, track, _ago(minutes=5))
        await _set_asset_state(world, asset, "missing")
        historial = await client.get(_HISTORY, headers=headers)

    items = historial.json()["items"]
    assert [i["listen_id"] for i in items] == [str(listen_id)]
    assert items[0]["row"]["availability"] == "not_available"
