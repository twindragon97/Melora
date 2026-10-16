"""Contexto de playlist en escuchas, historial y Recently played (M9 T2) contra PostgreSQL real.

S7: `POST /me/listens` con `context: playlist` degrada a `other` cuando la
playlist no es del usuario (sin oraculo: misma respuesta que un UUID
inexistente); una propia se guarda aunque se borre luego.
S8: `GET /me/recently-played` muestra la playlist viva del usuario con su
nombre actual y se salta la borrada o ajena sin caer al album de la pista.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_history_routes import _HISTORY, _RECENT, World, _client, _login
from tests.integration.test_playlist_routes import _PATH, _create, _etag, _visible_track

_LISTENS = "/api/v1/me/listens"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def world(test_db_env: Settings):
    seeded = World(test_db_env)
    yield seeded
    async with seeded.engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM listen WHERE user_id = ANY(:u)"), {"u": seeded.user_ids}
        )
        await connection.execute(
            text(
                "DELETE FROM playlist_item WHERE playlist_id IN "
                "(SELECT id FROM playlist WHERE user_id = ANY(:u))"
            ),
            {"u": seeded.user_ids},
        )
        await connection.execute(
            text("DELETE FROM playlist WHERE user_id = ANY(:u)"), {"u": seeded.user_ids}
        )
    await seeded.cleanup()


async def _listen(
    client: httpx.AsyncClient, headers, track: uuid.UUID, context_id: uuid.UUID | str
) -> httpx.Response:
    start = datetime.now(timezone.utc) - timedelta(minutes=10)
    item = {
        "client_listen_id": str(uuid.uuid4()),
        "track_id": str(track),
        "started_at": start.isoformat(),
        "played_ms": 200000,
        "duration_ms": 200000,
        "context": {"kind": "playlist", "id": str(context_id)},
    }
    response = await client.post(_LISTENS, json={"items": [item]}, headers=headers)
    assert response.status_code == 200, response.text
    return response


def _statuses(response: httpx.Response) -> list[str]:
    return [result["status"] for result in response.json()["results"]]


async def _history_contexts(client, headers) -> list[dict]:
    response = await client.get(_HISTORY, headers=headers)
    assert response.status_code == 200, response.text
    return [item["context"] for item in response.json()["items"]]


async def _recent(client, headers) -> list[dict]:
    response = await client.get(_RECENT, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_playlist_ajena_o_inexistente_degrada_a_other_sin_oraculo(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, a = await _login(world, client)
        _, b = await _login(world, client)
        ajena = await _create(client, b, name="De B")
        r_ajena = await _listen(client, a, track, ajena["id"])
        contexts_ajena = await _history_contexts(client, a)
        r_fantasma = await _listen(client, a, track, uuid.uuid4())
        contexts_todas = await _history_contexts(client, a)
    assert _statuses(r_ajena) == ["recorded"] and _statuses(r_fantasma) == ["recorded"]
    assert r_ajena.status_code == r_fantasma.status_code
    # Sin oraculo: mismas claves y mismo estado en ambos casos.
    assert set(r_ajena.json()["results"][0]) == set(r_fantasma.json()["results"][0])
    assert [c["kind"] for c in contexts_ajena] == ["other"]
    assert all(c["kind"] == "other" for c in contexts_todas) and len(contexts_todas) == 2
    assert all(c["id"] != ajena["id"] for c in contexts_todas)


async def test_playlist_propia_se_guarda_y_sobrevive_al_borrado(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, a = await _login(world, client)
        propia = await _create(client, a, name="Mia")
        await _listen(client, a, track, propia["id"])
        antes = await _history_contexts(client, a)
        borrada = await client.delete(f"{_PATH}/{propia['id']}", headers=a)
        despues = await _history_contexts(client, a)
    assert borrada.status_code == 204, borrada.text
    assert antes == [{"kind": "playlist", "id": propia["id"]}]
    assert despues == [{"kind": "playlist", "id": propia["id"]}]


async def test_recently_played_muestra_nombre_actual_y_omite_la_borrada_sin_caer_al_album(
    world: World,
) -> None:
    track = await _visible_track(world)
    await world.album(track)
    async with _client() as client:
        _, a = await _login(world, client)
        propia = await _create(client, a, name="Primer nombre")
        await _listen(client, a, track, propia["id"])
        viva = await _recent(client, a)
        renombrada = await client.patch(
            f"{_PATH}/{propia['id']}",
            json={"name": "Nombre nuevo"},
            headers={**a, **_etag(propia["revision"])},
        )
        tras_renombrar = await _recent(client, a)
        await client.delete(f"{_PATH}/{propia['id']}", headers=a)
        tras_borrar = await _recent(client, a)
    assert [(i["kind"], i["playlist"]["id"], i["playlist"]["name"]) for i in viva] == [
        ("playlist", propia["id"], "Primer nombre")
    ]
    assert renombrada.status_code == 200, renombrada.text
    assert [i["playlist"]["name"] for i in tras_renombrar] == ["Nombre nuevo"]
    # La pista pertenece a un album, pero la escucha tenia contexto playlist.
    assert tras_borrar == []


async def test_escucha_con_playlist_ajena_no_sale_como_playlist_en_nadie(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, a = await _login(world, client)
        _, b = await _login(world, client)
        ajena = await _create(client, b, name="De B")
        await _listen(client, a, track, ajena["id"])
        recientes_a = await _recent(client, a)
        recientes_b = await _recent(client, b)
    assert not any(i["kind"] == "playlist" for i in recientes_a + recientes_b)
    assert recientes_b == []
