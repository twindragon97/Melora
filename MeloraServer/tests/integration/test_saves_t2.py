"""Integración HTTP de álbumes guardados y artistas seguidos (M10 T2, S8-S11) contra PostgreSQL real.

Cubre lo que las pruebas cortas de cada pieza (`test_saves_store.py`,
`test_library_follow_routes.py`, `test_library_summary.py`, las de S10 en
`test_catalog_routes.py`) dejaron fuera: aislamiento por HTTP, cascada al borrar
un usuario con el rol `app`, `RESTRICT` del esquema, el 404 sin escritura y la
carrera de varios `PUT`.

No se repite aquí lo que ya cubren:
- el resumen de A no cambia con las escrituras de B
  (`test_library_summary.py::test_el_resumen_cuenta_lo_del_solicitante_...`);
- `user_state` de la página de álbum/artista según quién guardó/siguió
  (`test_catalog_routes.py`, S10); aquí solo se comprueba, dentro del test de
  aislamiento, que el guardado **hecho por HTTP** de B no aparece en la de A.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import obtain_tombstone, pseudonymize_audit
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from tests.support.subject_digest import TEST_KEYRING
from tests.integration.test_history_routes import World, _client, _login

_ALBUMS = "/api/v1/me/library/albums"
_ARTISTS = "/api/v1/me/library/artists"
_FOREIGN_KEY_VIOLATION = "23503"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def world(test_db_env: Settings):
    seeded = World(test_db_env)
    yield seeded
    async with seeded.engine.begin() as connection:
        params = {"al": seeded.album_ids, "ar": seeded.artist_ids, "t": seeded.track_ids}
        for statement in (
            "DELETE FROM saved_album WHERE album_id = ANY(:al)",
            "DELETE FROM followed_artist WHERE artist_id = ANY(:ar)",
            "DELETE FROM track_artist WHERE track_id = ANY(:t)",
        ):
            await connection.execute(text(statement), params)
    await seeded.cleanup()


async def _visible_album(world: World) -> tuple[uuid.UUID, uuid.UUID]:
    """Un álbum con una pista dentro y su artista, visible para cualquiera (como S10).

    `World.track()` no escribe `track_artist`, y `artist_visible_sql` pasa por ahí.
    """
    track = await world.track()
    album = await world.album(track)
    artist = world.artist_ids[-1]
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO track_artist (track_id, artist_id, role, position) "
                "VALUES (:t, :a, 'primary', 0)"
            ),
            {"t": track, "a": artist},
        )
    return album, artist


async def _standalone_artist(world: World) -> uuid.UUID:
    artist_id = uuid.uuid4()
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO artist (id, name, name_normalized, disambiguation, "
                "normalizer_version, created_at) "
                "VALUES (:id, 'Suelto', 'suelto', NULL, 1, :now)"
            ),
            {"id": artist_id, "now": datetime.now(timezone.utc)},
        )
    world.artist_ids.append(artist_id)
    return artist_id


async def _saved_by(world: World, album: uuid.UUID) -> list[uuid.UUID]:
    async with world.engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT user_id FROM saved_album WHERE album_id = :a"), {"a": album}
        )
        return list(rows.scalars().all())


async def _followed_by(world: World, artist: uuid.UUID) -> list[uuid.UUID]:
    async with world.engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT user_id FROM followed_artist WHERE artist_id = :a"), {"a": artist}
        )
        return list(rows.scalars().all())


async def _new_user(settings: Settings) -> uuid.UUID:
    name = f"saves-t2-del-{uuid.uuid4().hex[:10]}"
    return await create_user(
        settings,
        NewUser(
            username=name,
            email=f"{name}@example.test",
            password="correcaminos-azul-42",
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )


# --- 1. Aislamiento por HTTP --------------------------------------------------


async def test_b_no_lista_ni_borra_los_albumes_guardados_de_a(world: World) -> None:
    album, _artist = await _visible_album(world)
    async with _client() as client:
        a_id, a = await _login(world, client)
        _b_id, b = await _login(world, client)
        put_a = await client.put(_ALBUMS, params={"id": str(album)}, headers=a)
        assert put_a.status_code == 200, put_a.text

        b_list = await client.get(_ALBUMS, headers=b)
        b_page = await client.get(f"/api/v1/albums/{album}", headers=b)
        b_delete = await client.delete(_ALBUMS, params={"id": str(album)}, headers=b)

        a_list = await client.get(_ALBUMS, headers=a)
        a_page = await client.get(f"/api/v1/albums/{album}", headers=a)

    assert b_list.status_code == 200 and b_list.json()["items"] == []
    assert b_page.json()["user_state"] == {"is_saved": False, "saved_at": None}
    # `DELETE` de B con el id de A: idempotente (204) y no toca lo de A.
    assert b_delete.status_code == 204
    assert [i["album"]["id"] for i in a_list.json()["items"]] == [str(album)]
    assert a_list.json()["items"][0]["saved_at"] == put_a.json()["saved_at"]
    assert a_page.json()["user_state"]["is_saved"] is True
    assert await _saved_by(world, album) == [a_id]


async def test_el_guardado_por_http_de_b_no_aparece_en_la_pagina_del_album_de_a(
    world: World,
) -> None:
    album, _artist = await _visible_album(world)
    async with _client() as client:
        a_id, a = await _login(world, client)
        _b_id, b = await _login(world, client)
        put_b = await client.put(_ALBUMS, params={"id": str(album)}, headers=b)
        a_page = await client.get(f"/api/v1/albums/{album}", headers=a)
        a_list = await client.get(_ALBUMS, headers=a)
        quitar_a = await client.delete(_ALBUMS, params={"id": str(album)}, headers=a)
        b_list = await client.get(_ALBUMS, headers=b)

    assert put_b.status_code == 200
    assert a_page.json()["user_state"] == {"is_saved": False, "saved_at": None}
    assert a_list.json()["items"] == []
    # Quitar el propio (que no existe) no se lleva el de B.
    assert quitar_a.status_code == 204
    assert [i["album"]["id"] for i in b_list.json()["items"]] == [str(album)]
    assert a_id not in await _saved_by(world, album)


async def test_b_no_lista_ni_deja_de_seguir_los_artistas_seguidos_de_a(world: World) -> None:
    _album, artist = await _visible_album(world)
    async with _client() as client:
        a_id, a = await _login(world, client)
        _b_id, b = await _login(world, client)
        put_a = await client.put(_ARTISTS, params={"id": str(artist)}, headers=a)
        assert put_a.status_code == 200, put_a.text

        b_list = await client.get(_ARTISTS, headers=b)
        b_page = await client.get(f"/api/v1/artists/{artist}", headers=b)
        b_delete = await client.delete(_ARTISTS, params={"id": str(artist)}, headers=b)

        a_list = await client.get(_ARTISTS, headers=a)
        a_page = await client.get(f"/api/v1/artists/{artist}", headers=a)

    assert b_list.status_code == 200 and b_list.json()["items"] == []
    assert b_page.json()["user_state"] == {"is_followed": False, "followed_at": None}
    assert b_delete.status_code == 204
    assert [i["artist"]["id"] for i in a_list.json()["items"]] == [str(artist)]
    assert a_list.json()["items"][0]["followed_at"] == put_a.json()["followed_at"]
    assert a_page.json()["user_state"]["is_followed"] is True
    assert await _followed_by(world, artist) == [a_id]


# --- 2. Borrar un usuario con el rol `app` -------------------------------------


async def test_borrar_un_usuario_con_el_rol_app_se_lleva_sus_guardados_y_seguidos_y_no_los_de_otro(
    world: World, test_db_env: Settings
) -> None:
    album, artist = await _visible_album(world)
    victim, bystander = await _new_user(test_db_env), await _new_user(test_db_env)
    async with world.engine.begin() as connection:
        for user in (victim, bystander):
            await connection.execute(
                text("INSERT INTO saved_album (user_id, album_id) VALUES (:u, :a)"),
                {"u": user, "a": album},
            )
            await connection.execute(
                text("INSERT INTO followed_artist (user_id, artist_id) VALUES (:u, :a)"),
                {"u": user, "a": artist},
            )
    assert sorted(await _saved_by(world, album)) == sorted([victim, bystander])

    # El orden de ADR-0004 §13.3: primero se seudonimiza el rastro de auditoría
    # (como propietario) y luego `DELETE FROM app_user` con el rol `app`.
    keyring = Keyring(active_version=1, keys_by_version={1: os.urandom(32)})
    async with world.engine.begin() as connection:
        tombstone = await obtain_tombstone(connection, keyring, victim)
        await pseudonymize_audit(connection, tombstone, user_id=victim)
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with app_engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM app_user WHERE id = :id"), {"id": victim}
            )
    finally:
        await app_engine.dispose()

    assert await _saved_by(world, album) == [bystander]
    assert await _followed_by(world, artist) == [bystander]


# --- 3. RESTRICT --------------------------------------------------------------


async def test_borrar_un_album_con_guardados_falla_por_restrict_y_no_borra_nada(
    world: World,
) -> None:
    album, _artist = await _visible_album(world)
    async with _client() as client:
        uid, h = await _login(world, client)
        assert (await client.put(_ALBUMS, params={"id": str(album)}, headers=h)).status_code == 200

    with pytest.raises(IntegrityError) as excinfo:
        async with world.engine.begin() as connection:
            # `album_track` primero, como `World.delete_album`: así el fallo que se
            # prueba es el de `saved_album` y no el de la pista dentro del álbum.
            await connection.execute(text("DELETE FROM album_track WHERE album_id = :a"), {"a": album})
            await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album})

    assert excinfo.value.orig.sqlstate == _FOREIGN_KEY_VIOLATION
    assert "saved_album" in str(excinfo.value.orig)
    assert await _saved_by(world, album) == [uid]
    async with world.engine.connect() as connection:
        still = await connection.execute(text("SELECT 1 FROM album WHERE id = :a"), {"a": album})
        assert still.first() is not None
        tracks = await connection.execute(
            text("SELECT count(*) FROM album_track WHERE album_id = :a"), {"a": album}
        )
        assert tracks.scalar_one() == 1  # la transacción entera se revirtió


async def test_borrar_un_artista_con_seguidores_falla_por_restrict_y_no_borra_nada(
    world: World, test_db_env: Settings
) -> None:
    artist = await _standalone_artist(world)
    user = await _new_user(test_db_env)
    async with world.engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO followed_artist (user_id, artist_id) VALUES (:u, :a)"),
            {"u": user, "a": artist},
        )

    with pytest.raises(IntegrityError) as excinfo:
        async with world.engine.begin() as connection:
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})

    assert excinfo.value.orig.sqlstate == _FOREIGN_KEY_VIOLATION
    assert "followed_artist" in str(excinfo.value.orig)
    assert await _followed_by(world, artist) == [user]
    async with world.engine.connect() as connection:
        still = await connection.execute(text("SELECT 1 FROM artist WHERE id = :a"), {"a": artist})
        assert still.first() is not None


# --- 4. Guardar: álbum inexistente, repetición y carrera -----------------------


async def test_guardar_un_album_inexistente_da_404_y_no_escribe_nada(world: World) -> None:
    unknown = uuid.uuid4()
    async with _client() as client:
        _uid, h = await _login(world, client)
        response = await client.put(_ALBUMS, params={"id": str(unknown)}, headers=h)
        listed = await client.get(_ALBUMS, headers=h)

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "library.album_not_found"
    assert listed.json()["items"] == []
    assert await _saved_by(world, unknown) == []


async def test_guardar_dos_veces_devuelve_la_misma_fecha_y_una_sola_fila(world: World) -> None:
    album, _artist = await _visible_album(world)
    async with _client() as client:
        uid, h = await _login(world, client)
        first = await client.put(_ALBUMS, params={"id": str(album)}, headers=h)
        second = await client.put(_ALBUMS, params={"id": str(album)}, headers=h)

    assert first.status_code == second.status_code == 200
    assert first.json()["saved_at"] == second.json()["saved_at"]
    assert await _saved_by(world, album) == [uid]


async def test_put_simultaneos_del_mismo_album_dan_todos_200_con_la_misma_fecha_y_una_fila(
    world: World,
) -> None:
    album, _artist = await _visible_album(world)
    async with _client() as client:
        uid, h = await _login(world, client)
        responses = await asyncio.gather(
            *(client.put(_ALBUMS, params={"id": str(album)}, headers=h) for _ in range(8))
        )

    assert [r.status_code for r in responses] == [200] * 8, [r.text for r in responses]
    assert len({r.json()["saved_at"] for r in responses}) == 1
    assert await _saved_by(world, album) == [uid]


async def test_put_simultaneos_del_mismo_artista_dan_todos_200_con_la_misma_fecha_y_una_fila(
    world: World,
) -> None:
    _album, artist = await _visible_album(world)
    async with _client() as client:
        uid, h = await _login(world, client)
        responses = await asyncio.gather(
            *(client.put(_ARTISTS, params={"id": str(artist)}, headers=h) for _ in range(8))
        )

    assert [r.status_code for r in responses] == [200] * 8, [r.text for r in responses]
    assert len({r.json()["followed_at"] for r in responses}) == 1
    assert await _followed_by(world, artist) == [uid]
