"""`GET /me/library/summary` (M10 S11) contra PostgreSQL real.

Prueba corta de S11: el borrado en blando de una playlist no cuenta, una pista
likeada sin audio sí, y el resumen de un usuario no se mueve con lo que guarda
otro. El resto de la integración del milestone es T2.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_history_routes import World, _client, _login

_LIBRARY = "/api/v1/me/library"
_SUMMARY = _LIBRARY + "/summary"
_PLAYLISTS = "/api/v1/me/playlists"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def world(test_db_env: Settings):
    seeded = World(test_db_env)
    yield seeded
    async with seeded.engine.begin() as connection:
        params = {"u": seeded.user_ids, "al": seeded.album_ids, "ar": seeded.artist_ids}
        for statement in (
            "DELETE FROM playlist_item WHERE playlist_id IN "
            "(SELECT id FROM playlist WHERE user_id = ANY(:u))",
            "DELETE FROM playlist WHERE user_id = ANY(:u)",
            "DELETE FROM saved_album WHERE album_id = ANY(:al)",
            "DELETE FROM followed_artist WHERE artist_id = ANY(:ar)",
        ):
            await connection.execute(text(statement), params)
    await seeded.cleanup()


async def _follow(world: World, user_id: uuid.UUID, artist_id: uuid.UUID) -> None:
    # Directo a la base: el artista de la pista sembrada no es visible (sin audio),
    # y `PUT` lo rechazaría; el resumen cuenta la relación, no la visibilidad.
    async with world.engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO followed_artist (user_id, artist_id) VALUES (:u, :a)"),
            {"u": user_id, "a": artist_id},
        )


async def test_el_resumen_cuenta_lo_del_solicitante_y_no_se_mueve_con_lo_de_otro(
    world: World,
) -> None:
    liked_without_audio = await world.track()
    album = await world.album(liked_without_audio)
    artist = world.artist_ids[0]

    async with _client() as client:
        user_a, a = await _login(world, client)
        user_b, b = await _login(world, client)

        empty = await client.get(_SUMMARY, headers=a)
        assert empty.json() == {
            "liked_tracks": 0,
            "playlists": 0,
            "saved_albums": 0,
            "followed_artists": 0,
            "followed_external_artists": 0,
            "saved_external_albums": 0,
        }

        assert (
            await client.put(_LIBRARY + "/tracks", params={"id": str(liked_without_audio)}, headers=a)
        ).status_code == 200
        assert (
            await client.put(_LIBRARY + "/albums", params={"id": str(album)}, headers=a)
        ).status_code == 200
        await _follow(world, user_a, artist)
        kept = await client.post(_PLAYLISTS, json={"name": "Viva"}, headers=a)
        gone = await client.post(_PLAYLISTS, json={"name": "Borrada"}, headers=a)
        assert kept.status_code == gone.status_code == 201
        assert (
            await client.delete(f"{_PLAYLISTS}/{gone.json()['id']}", headers=a)
        ).status_code == 204

        before = await client.get(_SUMMARY, headers=a)

        # B guarda las mismas entidades del catálogo compartido: el resumen de A no cambia.
        await client.put(_LIBRARY + "/tracks", params={"id": str(liked_without_audio)}, headers=b)
        await client.put(_LIBRARY + "/albums", params={"id": str(album)}, headers=b)
        await _follow(world, user_b, artist)
        await client.post(_PLAYLISTS, json={"name": "De B"}, headers=b)

        after = await client.get(_SUMMARY, headers=a)
        of_b = await client.get(_SUMMARY, headers=b)

    expected = {
        "liked_tracks": 1,
        "playlists": 1,
        "saved_albums": 1,
        "followed_artists": 1,
        "followed_external_artists": 0,
        "saved_external_albums": 0,
    }
    assert before.status_code == 200
    assert before.json() == expected
    assert after.json() == expected
    assert of_b.json() == expected


async def test_sin_sesion_el_resumen_da_401() -> None:
    async with _client() as client:
        response = await client.get(_SUMMARY)
    assert response.status_code == 401
