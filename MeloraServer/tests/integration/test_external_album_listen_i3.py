"""Contexto `external_album` en escuchas, historial y Recently played (M10 v2 S7, D-215) contra PostgreSQL real.

`POST /me/listens` con `context: {"kind": "external_album", "id": "MPREb_...", "title": "..."}`
se guarda con el id y el titulo recortado; un id o un titulo invalido es
`rejected/invalid_context` por item. Recently played agrupa por (usuario, browse id)
y muestra el titulo de la escucha mas reciente. La regla de la mitad o 4 minutos se
aplica al ingestar (`not_counted`); Recently played no vuelve a filtrar.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.virtual_artwork_shape import assert_pending_virtual_artwork
from tests.integration.test_history_routes import _HISTORY, _RECENT, World, _client, _login
from tests.integration.test_playlist_routes import _visible_track

_LISTENS = "/api/v1/me/listens"
_ALBUM_A = "MPREb_aaaaaaaa"
_ALBUM_B = "MPREb_bbbbbbbb"
#: Carátulas que una prueba sembró; la fixture `world` las borra tras limpiar usuarios y pistas.
_ARTWORK_CREATED: list[uuid.UUID] = []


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
    async with seeded.engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM saved_external_album WHERE user_id = ANY(:u)"),
            {"u": seeded.user_ids},
        )
        await connection.execute(
            text("DELETE FROM artwork WHERE id = ANY(:ids)"), {"ids": list(_ARTWORK_CREATED)}
        )
    _ARTWORK_CREATED.clear()


def _context(browse_id: str | None, title: str | None) -> dict:
    context: dict = {"kind": "external_album"}
    if browse_id is not None:
        context["id"] = browse_id
    if title is not None:
        context["title"] = title
    return context


def _item(
    track: uuid.UUID, context: dict, *, minutes_ago: float = 10, played_ms: int = 200000
) -> dict:
    start = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return {
        "client_listen_id": str(uuid.uuid4()),
        "track_id": str(track),
        "started_at": start.isoformat(),
        "played_ms": played_ms,
        "duration_ms": 200000,
        "context": context,
    }


async def _post(client: httpx.AsyncClient, headers, *items: dict) -> list[dict]:
    response = await client.post(_LISTENS, json={"items": list(items)}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["results"]


async def _get_items(client: httpx.AsyncClient, headers, path: str) -> list[dict]:
    response = await client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def _stored(world: World) -> list[tuple]:
    async with world.engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT context_kind, context_external_album_browse_id, "
                "context_external_album_title FROM listen WHERE user_id = ANY(:u) "
                "ORDER BY started_at"
            ),
            {"u": world.user_ids},
        )
        return [tuple(row) for row in rows]


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# --- Ingesta -----------------------------------------------------------------


async def test_se_guarda_con_el_id_y_el_titulo_recortado(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, headers = await _login(world, client)
        results = await _post(client, headers, _item(track, _context(_ALBUM_A, "  Disco Uno \n")))

    assert [r["status"] for r in results] == ["recorded"]
    assert await _stored(world) == [("external_album", _ALBUM_A, "Disco Uno")]


async def test_titulo_de_500_se_acepta(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, headers = await _login(world, client)
        results = await _post(client, headers, _item(track, _context(_ALBUM_A, "t" * 500)))

    assert [r["status"] for r in results] == ["recorded"]


_INVALID_CONTEXTS = [
    pytest.param(_context(None, "Disco"), id="sin-id"),
    pytest.param(_context("MPREb_", "Disco"), id="id-sin-cuerpo"),
    pytest.param(_context("MPREb_" + "a" * 33, "Disco"), id="id-demasiado-largo"),
    pytest.param(_context("MPREb_ab cd", "Disco"), id="id-con-espacio"),
    pytest.param(_context("UC" + "a" * 22, "Disco"), id="id-de-artista"),
    pytest.param(_context(str(uuid.uuid4()), "Disco"), id="id-uuid"),
    pytest.param(_context(_ALBUM_A, None), id="sin-titulo"),
    pytest.param(_context(_ALBUM_A, ""), id="titulo-vacio"),
    pytest.param(_context(_ALBUM_A, "   \n "), id="titulo-en-blanco"),
    pytest.param(_context(_ALBUM_A, "t" * 501), id="titulo-de-501"),
    # `\x00` lo rechazaría Postgres y tumbaría el lote con 503 (el outbox lo reintentaría siempre).
    pytest.param(_context(_ALBUM_A, "Disco\x00Uno"), id="titulo-con-nul"),
    pytest.param(_context(_ALBUM_A, "Disco‮Uno"), id="titulo-con-bidi"),
    pytest.param(_context(_ALBUM_A, "Disco​Uno"), id="titulo-con-ancho-cero"),
]


@pytest.mark.parametrize("context", _INVALID_CONTEXTS)
async def test_contexto_invalido_se_rechaza_por_item_y_el_resto_del_lote_se_guarda(
    world: World, context: dict
) -> None:
    track = await _visible_track(world)
    bad = _item(track, context)
    good = _item(track, _context(_ALBUM_B, "Disco Bueno"), minutes_ago=20)
    async with _client() as client:
        _, headers = await _login(world, client)
        results = await _post(client, headers, bad, good)

    assert [(r["client_listen_id"], r["status"], r.get("reason")) for r in results] == [
        (bad["client_listen_id"], "rejected", "invalid_context"),
        (good["client_listen_id"], "recorded", None),
    ]
    assert await _stored(world) == [("external_album", _ALBUM_B, "Disco Bueno")]


async def test_una_escucha_que_no_cuenta_no_se_guarda_ni_sale_en_recently_played(
    world: World,
) -> None:
    track = await _visible_track(world)
    short = _item(track, _context(_ALBUM_A, "Disco Uno"), played_ms=99999)
    async with _client() as client:
        _, headers = await _login(world, client)
        results = await _post(client, headers, short)
        recent = await _get_items(client, headers, _RECENT)

    assert [r["status"] for r in results] == ["not_counted"]
    assert await _stored(world) == []
    assert recent == []


async def test_justo_la_mitad_cuenta(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, headers = await _login(world, client)
        results = await _post(
            client, headers, _item(track, _context(_ALBUM_A, "Disco Uno"), played_ms=100000)
        )

    assert [r["status"] for r in results] == ["recorded"]


# --- Historial ---------------------------------------------------------------


async def test_el_historial_devuelve_el_browse_id_como_id_del_contexto(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, headers = await _login(world, client)
        await _post(client, headers, _item(track, _context(_ALBUM_A, "Disco Uno")))
        history = await _get_items(client, headers, _HISTORY)

    assert [i["context"] for i in history] == [{"kind": "external_album", "id": _ALBUM_A}]


# --- Recently played ----------------------------------------------------------


async def test_dos_escuchas_del_mismo_album_dan_una_tarjeta_con_el_titulo_mas_reciente(
    world: World,
) -> None:
    track = await _visible_track(world)
    newer = _item(track, _context(_ALBUM_A, "Titulo Nuevo"), minutes_ago=5)
    async with _client() as client:
        _, headers = await _login(world, client)
        await _post(client, headers, _item(track, _context(_ALBUM_A, "Titulo Viejo"), minutes_ago=30))
        await _post(client, headers, newer)
        recent = await _get_items(client, headers, _RECENT)

    assert len(recent) == 1
    assert recent[0]["kind"] == "external_album"
    assert recent[0]["external_album"]["browse_id"] == _ALBUM_A
    assert recent[0]["external_album"]["title"] == "Titulo Nuevo"
    assert _instant(recent[0]["last_played_at"]) == _instant(newer["started_at"])
    assert set(recent[0]) == {"kind", "external_album", "last_played_at"}


async def test_dos_albumes_externos_dan_dos_tarjetas_la_mas_reciente_primero(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, headers = await _login(world, client)
        await _post(client, headers, _item(track, _context(_ALBUM_A, "Uno"), minutes_ago=30))
        await _post(client, headers, _item(track, _context(_ALBUM_B, "Dos"), minutes_ago=5))
        recent = await _get_items(client, headers, _RECENT)

    assert [i["external_album"]["browse_id"] for i in recent] == [_ALBUM_B, _ALBUM_A]


async def test_recently_played_de_un_usuario_no_aparece_a_otro(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _, a = await _login(world, client)
        _, b = await _login(world, client)
        await _post(client, a, _item(track, _context(_ALBUM_A, "Titulo De A")))
        await _post(client, b, _item(track, _context(_ALBUM_A, "Titulo De B"), minutes_ago=3))
        recent_a = await _get_items(client, a, _RECENT)
        recent_b = await _get_items(client, b, _RECENT)

    assert [i["external_album"]["title"] for i in recent_a] == ["Titulo De A"]
    assert [i["external_album"]["title"] for i in recent_b] == ["Titulo De B"]


# --- Carátula de la tarjeta (M27 F17) ------------------------------------------


async def _new_artwork(world: World) -> uuid.UUID:
    artwork_id = uuid.uuid4()
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO artwork (id, kind, state, content_hash) "
                "VALUES (:id, 'cover', 'available', :h)"
            ),
            {"id": artwork_id, "h": uuid.uuid4().hex * 2},
        )
    _ARTWORK_CREATED.append(artwork_id)
    return artwork_id


async def _give_track_artwork(world: World, track: uuid.UUID) -> uuid.UUID:
    artwork_id = await _new_artwork(world)
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET artwork_id = :a WHERE id = :t"), {"a": artwork_id, "t": track}
        )
    return artwork_id


async def _save_album(
    world: World, user_id: uuid.UUID, browse_id: str, artwork_id: uuid.UUID | None
) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO saved_external_album (id, user_id, provider, browse_id, title, "
                "artwork_id) VALUES (gen_random_uuid(), :u, 'youtube_music', :b, 'Guardado', :a)"
            ),
            {"u": user_id, "b": browse_id, "a": artwork_id},
        )


async def _recent_artwork(world: World, track: uuid.UUID):
    """La `artwork` de la tarjeta de `_ALBUM_A` tras una escucha de `track` de un usuario nuevo."""
    async with _client() as client:
        _, headers = await _login(world, client)
        await _post(client, headers, _item(track, _context(_ALBUM_A, "Disco")))
        recent = await _get_items(client, headers, _RECENT)
    return recent[0]["external_album"]["artwork"]


async def test_album_externo_guardado_con_caratula_sale_available_con_url(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        user_id, headers = await _login(world, client)
        saved_artwork = await _new_artwork(world)
        await _save_album(world, user_id, _ALBUM_A, saved_artwork)
        await _post(client, headers, _item(track, _context(_ALBUM_A, "Disco")))
        recent = await _get_items(client, headers, _RECENT)

    artwork = recent[0]["external_album"]["artwork"]
    assert artwork["artwork_id"] == str(saved_artwork)
    assert artwork["state"] == "available"
    assert artwork["url"]


async def test_album_externo_guardado_sin_caratula_lleva_el_virtual_de_su_fila(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        user_id, headers = await _login(world, client)
        await _save_album(world, user_id, _ALBUM_A, None)
        await _post(client, headers, _item(track, _context(_ALBUM_A, "Disco")))
        recent = await _get_items(client, headers, _RECENT)

    assert_pending_virtual_artwork(recent[0]["external_album"]["artwork"])


async def test_album_externo_no_guardado_usa_la_caratula_de_la_pista_escuchada(
    world: World,
) -> None:
    track = await _visible_track(world)
    track_artwork = await _give_track_artwork(world, track)

    artwork = await _recent_artwork(world, track)

    assert artwork["artwork_id"] == str(track_artwork)
    assert artwork["state"] == "available"
    assert artwork["url"]


async def test_album_externo_sin_fila_ni_caratula_de_pista_no_acuna_un_virtual_del_browse_id(
    world: World,
) -> None:
    """Sin nada que mostrar sale el `V` de la **pista** (propio del servidor), nunca uno del browse id."""
    track = await _visible_track(world)

    artwork = await _recent_artwork(world, track)

    assert_pending_virtual_artwork(artwork)
    other_track = await _visible_track(world)
    assert artwork != await _recent_artwork(world, other_track)


async def test_la_fila_guardada_de_otro_usuario_no_se_usa(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        owner_id, _ = await _login(world, client)
        foreign_artwork = await _new_artwork(world)
        await _save_album(world, owner_id, _ALBUM_A, foreign_artwork)
        _, headers = await _login(world, client)
        await _post(client, headers, _item(track, _context(_ALBUM_A, "Disco")))
        recent = await _get_items(client, headers, _RECENT)

    artwork = recent[0]["external_album"]["artwork"]
    assert artwork["artwork_id"] != str(foreign_artwork)
    assert_pending_virtual_artwork(artwork)
