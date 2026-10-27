"""S4b (D-257): biblioteca y Recently played resuelven por `album_provider_ref` (PostgreSQL real).

La copia se siembra directamente (`album` + `album_provider_ref`); el guardado y la escucha
usan las rutas reales. Con copia la tarjeta sale del catalogo y no se lee `saved_external_album`.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_external_album_listen_i3 import (
    _ALBUM_A,
    _ARTWORK_CREATED,
    _context,
    _get_items,
    _instant,
    _item,
    _new_artwork,
    _post,
)
from tests.integration.test_history_routes import _RECENT, World, _client, _login
from tests.integration.test_playlist_routes import _visible_track
from tests.integration.virtual_artwork_shape import assert_pending_virtual_artwork

_ALBUMS = "/api/v1/me/library/albums"
_COPY_TITLE = "Titulo Del Catalogo"
_LISTEN_TITLE = "Titulo De La Escucha"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def world(test_db_env: Settings):
    seeded = World(test_db_env)
    yield seeded
    async with seeded.engine.begin() as connection:
        params = {"al": seeded.album_ids, "u": seeded.user_ids}
        await connection.execute(text("DELETE FROM saved_album WHERE album_id = ANY(:al)"), params)
        await connection.execute(
            text("DELETE FROM album_provider_ref WHERE album_id = ANY(:al)"), params
        )
        await connection.execute(
            text("DELETE FROM saved_external_album WHERE user_id = ANY(:u)"), params
        )
    await seeded.cleanup()
    async with seeded.engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM artwork WHERE id = ANY(:ids)"), {"ids": list(_ARTWORK_CREATED)}
        )
    _ARTWORK_CREATED.clear()


async def _seed_album(
    world: World,
    *,
    browse_id: str | None,
    artwork_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Un album del catalogo de titulo `_COPY_TITLE`; con `browse_id`, copia de ese album externo."""
    track = await _visible_track(world)
    album = await world.album(track)
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE album SET title = :t, artwork_id = :a WHERE id = :id"),
            {"t": _COPY_TITLE, "a": artwork_id, "id": album},
        )
        if browse_id is not None:
            await connection.execute(
                text(
                    "INSERT INTO album_provider_ref (provider, external_id, album_id, fetched_at) "
                    "VALUES ('youtube_music', :b, :al, now())"
                ),
                {"b": browse_id, "al": album},
            )
    return album


async def _recent_card(world: World, album_title_context: str = _LISTEN_TITLE) -> dict:
    """La tarjeta de `_ALBUM_A` tras una escucha con titulo `album_title_context`."""
    track = await _visible_track(world)
    async with _client() as client:
        _, headers = await _login(world, client)
        await _post(client, headers, _item(track, _context(_ALBUM_A, album_title_context)))
        items = await _get_items(client, headers, _RECENT)
    assert len(items) == 1
    return items[0]["external_album"]


# --- 1. Biblioteca -------------------------------------------------------------


async def test_album_guardado_con_copia_lleva_browse_id_y_sin_copia_no_lleva_la_clave(
    world: World,
) -> None:
    with_copy = await _seed_album(world, browse_id=_ALBUM_A)
    without_copy = await _seed_album(world, browse_id=None)
    async with _client() as client:
        _, headers = await _login(world, client)
        for album in (with_copy, without_copy):
            put = await client.put(_ALBUMS, params={"id": str(album)}, headers=headers)
            assert put.status_code == 200, put.text
        response = await client.get(_ALBUMS, headers=headers)

    assert response.status_code == 200
    by_id = {item["album"]["id"]: item["album"] for item in response.json()["items"]}
    assert by_id[str(with_copy)]["browse_id"] == _ALBUM_A
    assert "browse_id" not in by_id[str(without_copy)]


async def test_detalle_de_album_copia_lleva_browse_id(world: World) -> None:
    album = await _seed_album(world, browse_id=_ALBUM_A)
    async with _client() as client:
        _, headers = await _login(world, client)
        response = await client.get(f"/api/v1/albums/{album}", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["browse_id"] == _ALBUM_A


async def test_detalle_de_album_sin_copia_no_lleva_la_clave_browse_id(world: World) -> None:
    album = await _seed_album(world, browse_id=None)
    async with _client() as client:
        _, headers = await _login(world, client)
        response = await client.get(f"/api/v1/albums/{album}", headers=headers)

    assert response.status_code == 200, response.text
    assert "browse_id" not in response.json()


# --- 2-4. Recently played con copia -----------------------------------------------


async def test_con_copia_sin_caratula_el_titulo_es_el_del_catalogo_y_el_virtual_es_del_album(
    world: World,
) -> None:
    await _seed_album(world, browse_id=_ALBUM_A, artwork_id=None)

    card = await _recent_card(world)

    assert card["browse_id"] == _ALBUM_A
    assert card["title"] == _COPY_TITLE != _LISTEN_TITLE
    assert_pending_virtual_artwork(card["artwork"])


async def test_con_copia_y_caratula_se_usa_la_del_album(world: World) -> None:
    artwork = await _new_artwork(world)
    await _seed_album(world, browse_id=_ALBUM_A, artwork_id=artwork)

    card = await _recent_card(world)

    assert card["title"] == _COPY_TITLE
    assert card["artwork"]["artwork_id"] == str(artwork)
    assert card["artwork"]["state"] == "available"
    assert card["artwork"]["url"]


async def test_con_copia_no_se_lee_la_fila_heredada_aunque_exista(world: World) -> None:
    legacy_artwork = await _new_artwork(world)
    await _seed_album(world, browse_id=_ALBUM_A, artwork_id=None)
    track = await _visible_track(world)
    async with _client() as client:
        user_id, headers = await _login(world, client)
        async with world.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO saved_external_album (id, user_id, provider, browse_id, title, "
                    "artwork_id) VALUES (gen_random_uuid(), :u, 'youtube_music', :b, 'Heredado', :a)"
                ),
                {"u": user_id, "b": _ALBUM_A, "a": legacy_artwork},
            )
        await _post(client, headers, _item(track, _context(_ALBUM_A, _LISTEN_TITLE)))
        (item,) = await _get_items(client, headers, _RECENT)

    card = item["external_album"]
    assert card["title"] == _COPY_TITLE
    assert card["artwork"]["artwork_id"] != str(legacy_artwork)
    assert_pending_virtual_artwork(card["artwork"])


async def test_con_copia_y_sin_filas_heredadas_funciona(world: World) -> None:
    """El caso de 0041: `saved_external_album` vacia."""
    await _seed_album(world, browse_id=_ALBUM_A)
    assert await _legacy_count(world) == 0

    card = await _recent_card(world)

    assert card["title"] == _COPY_TITLE
    assert_pending_virtual_artwork(card["artwork"])


async def _legacy_count(world: World) -> int:
    async with world.engine.connect() as connection:
        return (await connection.execute(text("SELECT count(*) FROM saved_external_album"))).scalar_one()


# --- 5. Sin copia: como antes -----------------------------------------------------


async def test_sin_copia_el_titulo_es_el_de_la_escucha(world: World) -> None:
    card = await _recent_card(world)

    assert card["title"] == _LISTEN_TITLE
    assert card["browse_id"] == _ALBUM_A


# --- 6. Escucha por la pista de una copia (f27822f) ----------------------------------

_NO_CONTEXT = None  # sin contexto: cae al album de la pista


async def _recent_items(world: World, album: uuid.UUID, *items_fn) -> list[dict]:
    """Publica las escuchas (de la pista del `album`) que construye cada `items_fn(track)`."""
    async with world.engine.connect() as connection:
        track = (
            await connection.execute(
                text("SELECT track_id FROM album_track WHERE album_id = :a"), {"a": album}
            )
        ).scalar_one()
    async with _client() as client:
        _, headers = await _login(world, client)
        await _post(client, headers, *(fn(track) for fn in items_fn))
        return await _get_items(client, headers, _RECENT)


async def test_escucha_sin_contexto_de_pista_de_copia_da_una_tarjeta_externa(world: World) -> None:
    album = await _seed_album(world, browse_id=_ALBUM_A)

    items = await _recent_items(world, album, lambda t: _item(t, _NO_CONTEXT))

    assert [i["kind"] for i in items] == ["external_album"]
    assert "album" not in items[0]
    assert items[0]["external_album"]["browse_id"] == _ALBUM_A
    assert items[0]["external_album"]["title"] == _COPY_TITLE


async def test_escucha_por_la_copia_y_explicita_del_mismo_browse_id_se_funden(
    world: World,
) -> None:
    album = await _seed_album(world, browse_id=_ALBUM_A)
    older = lambda t: _item(t, _NO_CONTEXT, minutes_ago=30)  # noqa: E731
    newer_item: dict = {}

    def newer(track: uuid.UUID) -> dict:
        newer_item.update(_item(track, _context(_ALBUM_A, _LISTEN_TITLE), minutes_ago=5))
        return newer_item

    items = await _recent_items(world, album, older, newer)

    assert len(items) == 1
    assert items[0]["kind"] == "external_album"
    assert items[0]["external_album"]["browse_id"] == _ALBUM_A
    assert _instant(items[0]["last_played_at"]) == _instant(newer_item["started_at"])


async def test_contexto_album_con_el_id_de_la_copia_da_tarjeta_externa(world: World) -> None:
    album = await _seed_album(world, browse_id=_ALBUM_A)

    items = await _recent_items(
        world, album, lambda t: _item(t, {"kind": "album", "id": str(album)})
    )

    assert [i["kind"] for i in items] == ["external_album"]
    assert items[0]["external_album"]["browse_id"] == _ALBUM_A
    assert items[0]["external_album"]["title"] == _COPY_TITLE


async def test_album_sin_copia_sigue_siendo_tarjeta_album(world: World) -> None:
    album = await _seed_album(world, browse_id=None)

    items = await _recent_items(
        world,
        album,
        lambda t: _item(t, {"kind": "album", "id": str(album)}, minutes_ago=20),
        lambda t: _item(t, _NO_CONTEXT, minutes_ago=5),
    )

    assert [(i["kind"], i["album"]["id"]) for i in items] == [("album", str(album))]
    assert "external_album" not in items[0]
