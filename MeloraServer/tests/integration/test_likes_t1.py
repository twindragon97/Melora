"""Integración HTTP de los likes (M10 T1, S1-S7) contra PostgreSQL real.

Cubre lo que las pruebas cortas de cada pieza (`test_like_store.py`,
`test_library_liked_routes.py`, los `user_state` de catálogo, historial,
playlist, búsqueda y páginas externas) dejaron fuera: aislamiento entre
usuarios por HTTP, permisos de lectura/escritura, cascada y `RESTRICT` del
esquema, el 404 uniforme de `PUT`, la carrera de dos `PUT` y la entrada en una
playlist de una pista que solo es «añadible» por estar likeada.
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
from tests.integration.seed_playback import enlazar, insertar_asset
from tests.integration.test_history_routes import World, _client, _login

_LIKED = "/api/v1/me/library/tracks"
_CONTAINS = _LIKED + "/contains"
_PLAYLISTS = "/api/v1/me/playlists"
_FOREIGN_KEY_VIOLATION = "23503"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def world(test_db_env: Settings):
    seeded = World(test_db_env)
    yield seeded
    async with seeded.engine.begin() as connection:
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


async def _track_with_audio(world: World) -> uuid.UUID:
    track = await world.track()
    async with world.engine.begin() as connection:
        asset = await insertar_asset(connection, state="available")
        await enlazar(
            connection, track, asset, is_primary=True, bound_at=datetime.now(timezone.utc)
        )
    return track


async def _set_asset_state(world: World, track: uuid.UUID, state: str) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE audio_asset SET state = :s WHERE id IN "
                "(SELECT asset_id FROM track_asset WHERE track_id = :t)"
            ),
            {"s": state, "t": track},
        )


async def _revoke_manage(world: World, user_id: uuid.UUID) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
                "VALUES (:u, 'library.manage.own', false, now())"
            ),
            {"u": user_id},
        )


async def _like_rows(world: World, track: uuid.UUID) -> list[uuid.UUID]:
    async with world.engine.connect() as connection:
        return list(
            (
                await connection.execute(
                    text("SELECT user_id FROM track_like WHERE track_id = :t"), {"t": track}
                )
            )
            .scalars()
            .all()
        )


async def _put(client: httpx.AsyncClient, headers, track) -> httpx.Response:
    return await client.put(_LIKED, params={"id": str(track)}, headers=headers)


async def _delete(client: httpx.AsyncClient, headers, track) -> httpx.Response:
    return await client.delete(_LIKED, params={"id": str(track)}, headers=headers)


async def _contains(client: httpx.AsyncClient, headers, *tracks) -> dict[str, bool]:
    response = await client.get(
        _CONTAINS, params={"ids": ",".join(str(t) for t in tracks)}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["liked"]


def _without_request_id(body: dict) -> dict:
    return {k: v for k, v in body.items() if k != "request_id"}


# --- 1. Aislamiento -----------------------------------------------------------


async def test_b_no_ve_no_lista_ni_borra_los_likes_de_a(world: World) -> None:
    track = await _track_with_audio(world)
    async with _client() as client:
        a_id, a = await _login(world, client)
        b_id, b = await _login(world, client)
        put_a = await _put(client, a, track)
        assert put_a.status_code == 200, put_a.text

        b_page = await client.get(_LIKED, headers=b)
        b_contains = await _contains(client, b, track)
        b_delete = await _delete(client, b, track)

        a_page = await client.get(_LIKED, headers=a)
        a_contains = await _contains(client, a, track)

    assert b_page.status_code == 200 and b_page.json()["items"] == []
    assert b_contains == {str(track): False}
    # `DELETE` de B con el id de A: idempotente (204) y no toca el like de A.
    assert b_delete.status_code == 204
    assert [i["row"]["track"]["id"] for i in a_page.json()["items"]] == [str(track)]
    assert a_page.json()["items"][0]["added_at"] == put_a.json()["liked_at"]
    assert a_contains == {str(track): True}
    assert await _like_rows(world, track) == [a_id]


async def test_cada_usuario_tiene_su_like_con_su_fecha_y_quitar_el_propio_no_toca_el_ajeno(
    world: World,
) -> None:
    track = await _track_with_audio(world)
    async with _client() as client:
        a_id, a = await _login(world, client)
        b_id, b = await _login(world, client)
        put_a = await _put(client, a, track)
        put_b = await _put(client, b, track)
        deleted_b = await _delete(client, b, track)
        a_contains = await _contains(client, a, track)
        b_contains = await _contains(client, b, track)

    assert put_a.status_code == put_b.status_code == 200
    assert put_b.json()["liked_at"] >= put_a.json()["liked_at"]
    assert deleted_b.status_code == 204
    assert a_contains == {str(track): True}
    assert b_contains == {str(track): False}
    assert await _like_rows(world, track) == [a_id]


# --- 2. Sin `library.manage.own` se lee pero no se escribe --------------------


async def test_sin_manage_own_se_lee_pero_no_se_escribe(world: World) -> None:
    liked = await _track_with_audio(world)
    other = await _track_with_audio(world)
    async with _client() as client:
        uid, h = await _login(world, client)
        assert (await _put(client, h, liked)).status_code == 200
        await _revoke_manage(world, uid)

        page = await client.get(_LIKED, headers=h)
        contains = await _contains(client, h, liked, other)
        put_new = await _put(client, h, other)
        delete_old = await _delete(client, h, liked)
        contains_after = await _contains(client, h, liked, other)

    assert page.status_code == 200
    assert [i["row"]["track"]["id"] for i in page.json()["items"]] == [str(liked)]
    assert contains == {str(liked): True, str(other): False}
    assert put_new.status_code == 403, put_new.text
    assert delete_old.status_code == 403, delete_old.text
    # Ni se escribió el nuevo ni se borró el viejo.
    assert contains_after == contains
    assert await _like_rows(world, other) == []
    assert await _like_rows(world, liked) == [uid]


# --- 3. Borrar un usuario con el rol `app` se lleva sus likes -----------------


async def test_borrar_un_usuario_con_el_rol_app_se_lleva_sus_likes_y_no_los_de_otro(
    world: World, test_db_env: Settings
) -> None:
    track = await _track_with_audio(world)

    async def new_user() -> uuid.UUID:
        name = f"likes-t1-del-{uuid.uuid4().hex[:10]}"
        return await create_user(
            test_db_env,
            NewUser(
                username=name,
                email=f"{name}@example.test",
                password="correcaminos-azul-42",
                role=Role.LISTENER,
            ),
            TEST_KEYRING,
        )

    victim, bystander = await new_user(), await new_user()
    await world.like(victim, track)
    await world.like(bystander, track)
    assert sorted(await _like_rows(world, track)) == sorted([victim, bystander])

    # El orden de ADR-0004 §13.3: primero se seudonimiza su rastro (como
    # propietario; `create_user` ya escribió auditoría) y luego `DELETE FROM
    # app_user` con el rol de la aplicación, que es el que se prueba aquí.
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

    assert await _like_rows(world, track) == [bystander]


# --- 4. RESTRICT --------------------------------------------------------------


async def test_borrar_una_pista_con_likes_falla_por_restrict_y_no_borra_nada(
    world: World,
) -> None:
    track = await world.track()
    async with _client() as client:
        uid, _h = await _login(world, client)
    await world.like(uid, track)

    with pytest.raises(IntegrityError) as excinfo:
        async with world.engine.begin() as connection:
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track})

    assert excinfo.value.orig.sqlstate == _FOREIGN_KEY_VIOLATION
    assert await _like_rows(world, track) == [uid]
    async with world.engine.connect() as connection:
        still = await connection.execute(text("SELECT 1 FROM track WHERE id = :t"), {"t": track})
        assert still.first() is not None


# --- 5. Pistas sin audio: álbum, ajena sin álbum, fusionada -------------------


async def test_like_de_pista_sin_audio_del_catalogo_anuncia_like_y_pasa_a_is_liked(
    world: World,
) -> None:
    track = await world.track()
    album = await world.album(track)
    async with _client() as client:
        uid, h = await _login(world, client)
        before = await client.get(f"/api/v1/albums/{album}", headers=h)
        put = await _put(client, h, track)
        after = await client.get(f"/api/v1/albums/{album}", headers=h)
        page = await client.get(_LIKED, headers=h)

    row_before = before.json()["items"][0]
    assert row_before["availability"] == "not_available"
    assert "like" in row_before["available_actions"]
    assert row_before["user_state"]["is_liked"] is False
    assert put.status_code == 200, put.text
    row_after = after.json()["items"][0]
    assert row_after["user_state"]["is_liked"] is True
    assert row_after["user_state"]["added_at"] == put.json()["liked_at"]
    assert [i["row"]["track"]["id"] for i in page.json()["items"]] == [str(track)]
    assert await _like_rows(world, track) == [uid]


async def test_like_de_pista_ajena_sin_audio_ni_album_da_el_mismo_404_que_un_inexistente(
    world: World,
) -> None:
    track = await _track_with_audio(world)
    async with _client() as client:
        _a_id, a = await _login(world, client)
        # Otro usuario la tiene en una playlist; luego se queda sin audio.
        playlist = await client.post(_PLAYLISTS, json={"name": "Del otro"}, headers=a)
        assert playlist.status_code == 201
        added = await client.post(
            f"{_PLAYLISTS}/{playlist.json()['id']}/items",
            json={"track_id": str(track)},
            headers={**a, "If-Match": f'"{playlist.json()["revision"]}"'},
        )
        assert added.status_code == 201, added.text
        await _set_asset_state(world, track, "missing")

        _b_id, b = await _login(world, client)
        ajena = await _put(client, b, track)
        inexistente = await _put(client, b, uuid.uuid4())

    assert ajena.status_code == inexistente.status_code == 404
    assert ajena.json()["code"] == inexistente.json()["code"] == "library.track_not_found"
    assert _without_request_id(ajena.json()) == _without_request_id(inexistente.json())
    assert await _like_rows(world, track) == []


async def test_like_de_una_pista_fusionada_da_404_aunque_este_en_un_album(world: World) -> None:
    track = await world.track()
    await world.album(track)
    survivor = await world.track()
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :s WHERE id = :t"),
            {"s": survivor, "t": track},
        )
    async with _client() as client:
        _uid, h = await _login(world, client)
        merged = await _put(client, h, track)
        unknown = await _put(client, h, uuid.uuid4())

    assert merged.status_code == 404, merged.text
    assert merged.json()["code"] == "library.track_not_found"
    assert _without_request_id(merged.json()) == _without_request_id(unknown.json())
    assert await _like_rows(world, track) == []


# --- 6. Concurrencia ----------------------------------------------------------


async def test_put_simultaneos_del_mismo_like_dan_todos_200_con_la_misma_fecha_y_una_fila(
    world: World,
) -> None:
    track = await _track_with_audio(world)
    async with _client() as client:
        uid, h = await _login(world, client)
        responses = await asyncio.gather(*(_put(client, h, track) for _ in range(8)))

    assert [r.status_code for r in responses] == [200] * 8, [r.text for r in responses]
    assert len({r.json()["liked_at"] for r in responses}) == 1
    assert await _like_rows(world, track) == [uid]


# --- 7. Playlist: «añadible» solo por estar likeada ---------------------------


async def test_pista_solo_anadible_por_estar_likeada_se_anade_a_una_playlist(
    world: World,
) -> None:
    track = await _track_with_audio(world)
    async with _client() as client:
        _a_id, a = await _login(world, client)
        _b_id, b = await _login(world, client)
        assert (await _put(client, a, track)).status_code == 200
        await _set_asset_state(world, track, "missing")  # sin audio, sin álbum, sin escuchas

        playlist_b = await client.post(_PLAYLISTS, json={"name": "B"}, headers=b)
        sin_like = await client.post(
            f"{_PLAYLISTS}/{playlist_b.json()['id']}/items",
            json={"track_id": str(track)},
            headers={**b, "If-Match": f'"{playlist_b.json()["revision"]}"'},
        )
        playlist_a = await client.post(_PLAYLISTS, json={"name": "A"}, headers=a)
        con_like = await client.post(
            f"{_PLAYLISTS}/{playlist_a.json()['id']}/items",
            json={"track_id": str(track)},
            headers={**a, "If-Match": f'"{playlist_a.json()["revision"]}"'},
        )
        crear = await client.post(
            _PLAYLISTS, json={"name": "C", "initial_track_id": str(track)}, headers=a
        )

    # Control: sin el like, la misma pista no se puede añadir.
    assert sin_like.status_code == 422, sin_like.text
    assert sin_like.json()["code"] == "playlist.unknown_track"
    assert con_like.status_code == 201, con_like.text
    assert crear.status_code == 201, crear.text


# --- Paginación estable con un like nuevo entre páginas -----------------------


async def test_un_like_nuevo_entre_paginas_no_duplica_ni_salta(world: World) -> None:
    tracks = [await _track_with_audio(world) for _ in range(4)]
    async with _client() as client:
        _uid, h = await _login(world, client)
        for track in tracks[:3]:
            assert (await _put(client, h, track)).status_code == 200
        first = await client.get(_LIKED, params={"limit": 2}, headers=h)
        assert (await _put(client, h, tracks[3])).status_code == 200
        second = await client.get(
            _LIKED, params={"limit": 2, "cursor": first.json()["next_cursor"]}, headers=h
        )

    seen = [i["row"]["track"]["id"] for i in first.json()["items"] + second.json()["items"]]
    # Orden: el más reciente primero; el nuevo cae antes del cursor y no aparece.
    assert seen == [str(tracks[2]), str(tracks[1]), str(tracks[0])]
    assert second.json()["next_cursor"] is None


# --- Una pista likeada que dejó de verse se puede quitar ----------------------


async def test_una_pista_likeada_que_dejo_de_verse_se_puede_quitar(world: World) -> None:
    track = await _track_with_audio(world)
    async with _client() as client:
        uid, h = await _login(world, client)
        assert (await _put(client, h, track)).status_code == 200
        await _set_asset_state(world, track, "missing")  # ya no es visible para nadie

        antes = await client.get(_LIKED, headers=h)
        quitar = await _delete(client, h, track)
        despues = await client.get(_LIKED, headers=h)

    assert [i["row"]["track"]["id"] for i in antes.json()["items"]] == [str(track)]
    assert quitar.status_code == 204
    assert despues.json()["items"] == []
    assert await _like_rows(world, track) == []
