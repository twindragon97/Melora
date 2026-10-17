"""Contexto `liked_songs` en escuchas, historial y Recently played (M10 T3, S12-S13) contra PostgreSQL real.

S12: `POST /me/listens` con `context: {"kind": "liked_songs"}` se guarda y el
historial lo devuelve con `id: null`; con un `id` es un contexto mal formado
(`rejected/invalid_context` por ítem, el resto del lote se guarda).
S13: `GET /me/recently-played` muestra **una** tarjeta de Liked por usuario con
`track_count` de los likes del propio usuario (0 incluido) y la escucha de Liked
nunca sale como el álbum de la pista.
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
from tests.integration.test_playlist_routes import _visible_track

_LISTENS = "/api/v1/me/listens"
_LIKED_CONTEXT = {"kind": "liked_songs"}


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
    await seeded.cleanup()


def _item(track: uuid.UUID, context: dict, *, minutes_ago: float = 10) -> dict:
    start = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return {
        "client_listen_id": str(uuid.uuid4()),
        "track_id": str(track),
        "started_at": start.isoformat(),
        "played_ms": 200000,
        "duration_ms": 200000,
        "context": context,
    }


async def _post(client: httpx.AsyncClient, headers, *items: dict) -> list[dict]:
    response = await client.post(_LISTENS, json={"items": list(items)}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["results"]


async def _history(client, headers) -> list[dict]:
    response = await client.get(_HISTORY, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def _recent(client, headers) -> list[dict]:
    response = await client.get(_RECENT, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# --- S12: guardar y leer ------------------------------------------------------


async def test_escucha_liked_songs_se_guarda_y_el_historial_la_devuelve_con_id_null(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, a = await _login(world, client)
        results = await _post(client, a, _item(track, _LIKED_CONTEXT))
        history = await _history(client, a)

    assert [r["status"] for r in results] == ["recorded"]
    assert [i["context"] for i in history] == [{"kind": "liked_songs", "id": None}]


async def test_liked_songs_con_id_se_rechaza_por_item_y_el_resto_del_lote_se_guarda(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, a = await _login(world, client)
        malformada = _item(track, {"kind": "liked_songs", "id": str(uuid.uuid4())})
        buena = _item(track, _LIKED_CONTEXT, minutes_ago=20)
        results = await _post(client, a, malformada, buena)
        history = await _history(client, a)

    assert [(r["client_listen_id"], r["status"], r.get("reason")) for r in results] == [
        (malformada["client_listen_id"], "rejected", "invalid_context"),
        (buena["client_listen_id"], "recorded", None),
    ]
    assert [i["context"] for i in history] == [{"kind": "liked_songs", "id": None}]
    assert [i["listen_id"] is not None for i in history] == [True]


# --- S13: Recently played -----------------------------------------------------


async def test_dos_escuchas_de_liked_dan_una_tarjeta_con_la_hora_de_la_mas_reciente(
    world: World,
) -> None:
    track = await _visible_track(world)
    other = await _visible_track(world)
    newer = _item(other, _LIKED_CONTEXT, minutes_ago=5)
    async with _client() as client:
        _, a = await _login(world, client)
        await _post(client, a, _item(track, _LIKED_CONTEXT, minutes_ago=30))
        await _post(client, a, newer)
        recent = await _recent(client, a)

    assert [i["kind"] for i in recent] == ["liked_songs"]
    assert recent[0]["liked_songs"] == {"track_count": 0}
    assert _instant(recent[0]["last_played_at"]) == _instant(newer["started_at"])


async def test_la_tarjeta_de_liked_de_a_no_aparece_a_b(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, a = await _login(world, client)
        _, b = await _login(world, client)
        await _post(client, a, _item(track, _LIKED_CONTEXT))
        recent_a = await _recent(client, a)
        recent_b = await _recent(client, b)

    assert [i["kind"] for i in recent_a] == ["liked_songs"]
    assert recent_b == []


async def test_track_count_es_0_sin_likes_y_cuenta_solo_los_del_propio_usuario(
    world: World,
) -> None:
    tracks = [await _visible_track(world) for _ in range(3)]
    async with _client() as client:
        a_id, a = await _login(world, client)
        b_id, b = await _login(world, client)
        await _post(client, a, _item(tracks[0], _LIKED_CONTEXT))
        await _post(client, b, _item(tracks[0], _LIKED_CONTEXT))
        sin_likes = await _recent(client, a)
        await world.like(a_id, tracks[0])
        await world.like(a_id, tracks[1])
        for track in tracks:
            await world.like(b_id, track)
        recent_a = await _recent(client, a)
        recent_b = await _recent(client, b)

    assert sin_likes[0]["liked_songs"] == {"track_count": 0}
    assert recent_a[0]["liked_songs"] == {"track_count": 2}
    assert recent_b[0]["liked_songs"] == {"track_count": 3}


async def test_escucha_de_liked_no_sale_como_el_album_de_la_pista(world: World) -> None:
    track = await _visible_track(world)
    await world.album(track)
    async with _client() as client:
        _, a = await _login(world, client)
        await _post(client, a, _item(track, _LIKED_CONTEXT))
        recent = await _recent(client, a)

    assert [i["kind"] for i in recent] == ["liked_songs"]
    assert not any(i["kind"] == "album" for i in recent)
