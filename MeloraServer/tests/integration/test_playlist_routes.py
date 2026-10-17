"""Rutas HTTP de playlists (M9 T1) contra PostgreSQL real.

Capa HTTP: aislamiento, `If-Match`, visibilidad D-150, duplicados, permisos y
tope de cuerpo. Las posiciones densas a nivel de almacen ya las cubre
`test_playlist_store.py`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.seed_playback import enlazar, insertar_asset
from tests.integration.test_history_routes import World, _client, _login

_PATH = "/api/v1/me/playlists"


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


async def _visible_track(world: World, state: str = "available") -> uuid.UUID:
    track = await world.track()
    async with world.engine.begin() as connection:
        asset = await insertar_asset(connection, state=state)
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


async def _playlist_count(world: World) -> int:
    async with world.engine.connect() as connection:
        return (
            await connection.execute(
                text("SELECT count(*) FROM playlist WHERE user_id = ANY(:u)"),
                {"u": world.user_ids},
            )
        ).scalar_one()


async def _item_count(world: World) -> int:
    async with world.engine.connect() as connection:
        return (
            await connection.execute(
                text(
                    "SELECT count(*) FROM playlist_item WHERE playlist_id IN "
                    "(SELECT id FROM playlist WHERE user_id = ANY(:u))"
                ),
                {"u": world.user_ids},
            )
        ).scalar_one()


async def _revoke_manage(world: World, user_id: uuid.UUID) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
                "VALUES (:u, 'playlists.manage.own', false, now())"
            ),
            {"u": user_id},
        )


def _etag(revision: int) -> dict[str, str]:
    return {"If-Match": f'"{revision}"'}


async def _create(client: httpx.AsyncClient, headers, name="Mi lista", **extra) -> dict:
    response = await client.post(_PATH, json={"name": name, **extra}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


async def _add(client, headers, playlist_id, track, *, revision=None, **extra) -> httpx.Response:
    sent = dict(headers)
    if revision is not None:
        sent.update(_etag(revision))
    return await client.post(
        f"{_PATH}/{playlist_id}/items",
        json={"track_id": str(track), **extra},
        headers=sent,
    )


async def _detail(client, headers, playlist_id) -> dict:
    response = await client.get(f"{_PATH}/{playlist_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _without_request_id(body: dict) -> dict:
    return {k: v for k, v in body.items() if k != "request_id"}


async def test_playlist_ajena_da_404_identico_en_todas_las_rutas_y_queda_intacta(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _a_id, a = await _login(world, client)
        _b_id, b = await _login(world, client)
        playlist = await _create(client, a, name="Privada de A")
        playlist_id = playlist["id"]
        added = await _add(client, a, playlist_id, track, revision=playlist["revision"])
        assert added.status_code == 201
        item_id = added.json()["item_id"]
        revision = added.json()["revision"]
        antes = await _detail(client, a, playlist_id)

        inexistente = uuid.uuid4()
        propias = await client.get(f"{_PATH}/{inexistente}", headers=b)
        respuestas = [
            await client.get(f"{_PATH}/{playlist_id}", headers=b),
            await client.patch(
                f"{_PATH}/{playlist_id}", json={"name": "Robada"}, headers={**b, **_etag(revision)}
            ),
            await client.delete(f"{_PATH}/{playlist_id}", headers=b),
            await _add(client, b, playlist_id, track, revision=revision),
            await client.delete(
                f"{_PATH}/{playlist_id}/items/{item_id}", headers={**b, **_etag(revision)}
            ),
            await client.post(
                f"{_PATH}/{playlist_id}/items/{item_id}/move",
                json={"to_index": 0},
                headers={**b, **_etag(revision)},
            ),
        ]
        listado_b = await client.get(_PATH, headers=b)
        despues = await _detail(client, a, playlist_id)

    assert propias.status_code == 404
    for respuesta in respuestas:
        assert respuesta.status_code == 404, respuesta.text
        assert respuesta.json()["code"] == "playlist.not_found"
        assert _without_request_id(respuesta.json()) == _without_request_id(propias.json())
    assert listado_b.json() == {"items": []}
    assert despues == antes
    assert despues["playlist"]["name"] == "Privada de A"
    assert len(despues["items"]) == 1


async def test_if_match_ausente_o_viejo_en_patch_y_move_y_viejo_en_items_no_escribe(
    world: World,
) -> None:
    t1 = await _visible_track(world)
    t2 = await _visible_track(world)
    async with _client() as client:
        _uid, h = await _login(world, client)
        playlist = await _create(client, h, name="Original")
        pid = playlist["id"]
        first = await _add(client, h, pid, t1, revision=playlist["revision"])
        second = await _add(client, h, pid, t2, revision=first.json()["revision"])
        current = second.json()["revision"]
        stale = first.json()["revision"]
        assert stale != current
        item_id = first.json()["item_id"]
        before = await _detail(client, h, pid)

        patch_sin = await client.patch(f"{_PATH}/{pid}", json={"name": "X"}, headers=h)
        patch_viejo = await client.patch(
            f"{_PATH}/{pid}", json={"name": "X"}, headers={**h, **_etag(stale)}
        )
        move_sin = await client.post(
            f"{_PATH}/{pid}/items/{item_id}/move", json={"to_index": 1}, headers=h
        )
        move_viejo = await client.post(
            f"{_PATH}/{pid}/items/{item_id}/move",
            json={"to_index": 1},
            headers={**h, **_etag(stale)},
        )
        add_viejo = await _add(client, h, pid, t1, revision=stale, allow_duplicate=True)
        remove_viejo = await client.delete(
            f"{_PATH}/{pid}/items/{item_id}", headers={**h, **_etag(stale)}
        )
        after = await _detail(client, h, pid)

    assert patch_sin.status_code == 428
    assert patch_sin.json()["code"] == "precondition.if_match_required"
    assert move_sin.status_code == 428
    for respuesta in (patch_viejo, move_viejo, add_viejo, remove_viejo):
        assert respuesta.status_code == 409, respuesta.text
        assert respuesta.json()["code"] == "conflict.playlist_revision"
    assert after == before
    assert after["playlist"]["name"] == "Original"
    assert after["playlist"]["revision"] == current


async def test_pista_no_visible_o_inexistente_da_422_y_no_escribe_nada(world: World) -> None:
    oculta = await world.track()  # sin audio ni solicitud: D-150
    visible = await _visible_track(world)
    async with _client() as client:
        _uid, h = await _login(world, client)
        crear_oculta = await client.post(
            _PATH, json={"name": "A", "initial_track_id": str(oculta)}, headers=h
        )
        crear_inexistente = await client.post(
            _PATH, json={"name": "B", "initial_track_id": str(uuid.uuid4())}, headers=h
        )
        sin_playlists = await _playlist_count(world)

        playlist = await _create(client, h, name="Con una", initial_track_id=str(visible))
        pid = playlist["id"]
        antes = await _detail(client, h, pid)
        anadir_oculta = await _add(client, h, pid, oculta, revision=playlist["revision"])
        anadir_inexistente = await _add(client, h, pid, uuid.uuid4(), revision=playlist["revision"])
        despues = await _detail(client, h, pid)

    for respuesta in (crear_oculta, crear_inexistente, anadir_oculta, anadir_inexistente):
        assert respuesta.status_code == 422, respuesta.text
        assert respuesta.json()["code"] == "playlist.unknown_track"
    assert crear_oculta.json()["detail"] == crear_inexistente.json()["detail"]
    assert sin_playlists == 0
    assert despues == antes
    assert await _playlist_count(world) == 1
    assert await _item_count(world) == 1


async def test_duplicado_da_409_sin_escribir_y_allow_duplicate_deja_dos_items(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _uid, h = await _login(world, client)
        playlist = await _create(client, h)
        pid = playlist["id"]
        primero = await _add(client, h, pid, track, revision=playlist["revision"])
        revision = primero.json()["revision"]
        repetido = await _add(client, h, pid, track, revision=revision)
        tras_409 = await _detail(client, h, pid)
        permitido = await _add(client, h, pid, track, revision=revision, allow_duplicate=True)
        detalle = await _detail(client, h, pid)

    assert primero.status_code == 201 and primero.json()["position"] == 0
    assert repetido.status_code == 409
    assert repetido.json()["code"] == "playlist.track_already_present"
    assert len(tras_409["items"]) == 1
    assert tras_409["playlist"]["revision"] == revision
    assert permitido.status_code == 201 and permitido.json()["position"] == 1
    assert permitido.headers["ETag"] == f'"{permitido.json()["revision"]}"'
    ids = [i["item_id"] for i in detalle["items"]]
    assert len(ids) == 2 and len(set(ids)) == 2
    assert ids == [primero.json()["item_id"], permitido.json()["item_id"]]
    assert [i["row"]["track"]["id"] for i in detalle["items"]] == [str(track), str(track)]
    assert [i["row"]["position"] for i in detalle["items"]] == [1, 2]


async def test_sin_permiso_de_gestion_las_escrituras_dan_403_y_el_get_funciona(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        uid, h = await _login(world, client)
        playlist = await _create(client, h)
        pid = playlist["id"]
        added = await _add(client, h, pid, track, revision=playlist["revision"])
        item_id = added.json()["item_id"]
        revision = added.json()["revision"]
        await _revoke_manage(world, uid)
        con_if_match = {**h, **_etag(revision)}

        escrituras = [
            await client.post(_PATH, json={"name": "Z"}, headers=h),
            await client.patch(f"{_PATH}/{pid}", json={"name": "Z"}, headers=con_if_match),
            await client.delete(f"{_PATH}/{pid}", headers=h),
            await _add(client, h, pid, track, revision=revision, allow_duplicate=True),
            await client.delete(f"{_PATH}/{pid}/items/{item_id}", headers=con_if_match),
            await client.post(
                f"{_PATH}/{pid}/items/{item_id}/move", json={"to_index": 0}, headers=con_if_match
            ),
        ]
        listado = await client.get(_PATH, headers=h)
        detalle = await client.get(f"{_PATH}/{pid}", headers=h)

    for respuesta in escrituras:
        assert respuesta.status_code == 403, respuesta.text
    assert listado.status_code == 200 and len(listado.json()["items"]) == 1
    assert detalle.status_code == 200 and len(detalle.json()["items"]) == 1
    assert await _playlist_count(world) == 1
    assert await _item_count(world) == 1


async def test_cuerpo_de_mas_de_8_kib_da_413_y_no_escribe(world: World) -> None:
    async with _client() as client:
        _uid, h = await _login(world, client)
        grande = await client.post(_PATH, json={"name": "x" * (9 * 1024)}, headers=h)
        limite = await client.post(_PATH, json={"name": "ok"}, headers=h)

    assert grande.status_code == 413, grande.text
    assert limite.status_code == 201
    assert await _playlist_count(world) == 1


async def test_quitar_dos_veces_no_sube_revision_y_move_a_item_ajeno_da_404(
    world: World,
) -> None:
    t1 = await _visible_track(world)
    t2 = await _visible_track(world)
    t3 = await _visible_track(world)
    async with _client() as client:
        _uid, h = await _login(world, client)
        a = await _create(client, h, name="A")
        b = await _create(client, h, name="B")
        r1 = await _add(client, h, a["id"], t1, revision=a["revision"])
        r2 = await _add(client, h, a["id"], t2, revision=r1.json()["revision"])
        r3 = await _add(client, h, a["id"], t3, revision=r2.json()["revision"])
        rb = await _add(client, h, b["id"], t1, revision=b["revision"])
        id1, id2, id3 = (r.json()["item_id"] for r in (r1, r2, r3))
        revision = r3.json()["revision"]

        mover = await client.post(
            f"{_PATH}/{a['id']}/items/{id3}/move",
            json={"to_index": 0},
            headers={**h, **_etag(revision)},
        )
        tras_move = await _detail(client, h, a["id"])
        fuera = await client.post(
            f"{_PATH}/{a['id']}/items/{id1}/move",
            json={"to_index": 9},
            headers={**h, **_etag(mover.json()["revision"])},
        )
        ajeno = await client.post(
            f"{_PATH}/{a['id']}/items/{rb.json()['item_id']}/move",
            json={"to_index": 0},
            headers={**h, **_etag(mover.json()["revision"])},
        )
        quitar = await client.delete(
            f"{_PATH}/{a['id']}/items/{id2}", headers={**h, **_etag(mover.json()["revision"])}
        )
        revision_tras_quitar = quitar.headers["ETag"]
        quitar_otra_vez = await client.delete(f"{_PATH}/{a['id']}/items/{id2}", headers=h)
        quitar_otra_vez_con_etag = await client.delete(
            f"{_PATH}/{a['id']}/items/{id2}", headers={**h, **_etag(int(revision_tras_quitar.strip('"')))}
        )
        final = await _detail(client, h, a["id"])

    assert mover.status_code == 200
    assert [i["item_id"] for i in tras_move["items"]] == [id3, id1, id2]
    assert tras_move["playlist"]["revision"] == mover.json()["revision"]
    assert fuera.status_code == 422 and fuera.json()["code"] == "playlist.index_out_of_range"
    assert ajeno.status_code == 404 and ajeno.json()["code"] == "playlist.item_not_found"
    assert quitar.status_code == 204
    assert quitar_otra_vez.status_code == 204
    assert quitar_otra_vez_con_etag.status_code == 204
    assert quitar_otra_vez_con_etag.headers["ETag"] == revision_tras_quitar
    assert final["playlist"]["revision"] == int(revision_tras_quitar.strip('"'))
    assert [i["item_id"] for i in final["items"]] == [id3, id1]


async def test_las_filas_del_detalle_ofrecen_add_to_playlist_aunque_no_haya_audio(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _uid, h = await _login(world, client)
        playlist = await _create(client, h)
        added = await _add(client, h, playlist["id"], track, revision=playlist["revision"])
        assert added.status_code == 201
        con_audio = await _detail(client, h, playlist["id"])
        await _set_asset_state(world, track, "missing")
        sin_audio = await _detail(client, h, playlist["id"])

    assert con_audio["items"][0]["row"]["availability"] == "available"
    assert "add_to_playlist" in con_audio["items"][0]["row"]["available_actions"]
    row = sin_audio["items"][0]["row"]
    assert row["availability"] == "not_available"
    assert row["audio"] is None
    assert "add_to_playlist" in row["available_actions"]


# --- D-177: que se puede anadir sin audio (is_track_addable_by_user) ---------


async def _in_album_without_audio(world: World) -> uuid.UUID:
    track = await world.track()
    await world.album(track)
    return track


async def test_pista_de_pagina_de_album_sin_audio_se_ofrece_y_se_puede_anadir(
    world: World,
) -> None:
    track = await _in_album_without_audio(world)
    album_id = world.album_ids[-1]
    async with _client() as client:
        _uid, h = await _login(world, client)
        pagina = await client.get(f"/api/v1/albums/{album_id}", headers=h)
        playlist = await _create(client, h)
        anadir = await _add(client, h, playlist["id"], track, revision=playlist["revision"])
        crear = await client.post(
            _PATH, json={"name": "Otra", "initial_track_id": str(track)}, headers=h
        )

    fila = pagina.json()["items"][0]
    assert fila["availability"] == "not_available"
    assert "add_to_playlist" in fila["available_actions"]
    assert anadir.status_code == 201, anadir.text
    assert crear.status_code == 201, crear.text
    assert await _item_count(world) == 2


async def test_pista_sin_album_ni_audio_pero_en_otra_playlist_propia_se_puede_anadir(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _uid, h = await _login(world, client)
        lista_a = await _create(client, h, name="A")
        primera = await _add(client, h, lista_a["id"], track, revision=lista_a["revision"])
        assert primera.status_code == 201
        await _set_asset_state(world, track, "missing")  # sin audio, sin job, sin album
        lista_b = await _create(client, h, name="B")
        segunda = await _add(client, h, lista_b["id"], track, revision=lista_b["revision"])

    assert segunda.status_code == 201, segunda.text
    assert await _item_count(world) == 2


async def test_pista_sin_album_ni_audio_con_escucha_propia_se_puede_anadir(
    world: World,
) -> None:
    track = await world.track()
    async with _client() as client:
        uid, h = await _login(world, client)
        await world.listen(uid, track, datetime.now(timezone.utc))
        playlist = await _create(client, h)
        anadir = await _add(client, h, playlist["id"], track, revision=playlist["revision"])

    assert anadir.status_code == 201, anadir.text


async def test_pista_ajena_sin_audio_ni_album_sigue_igual_que_un_uuid_inexistente(
    world: World,
) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _otro, h_otro = await _login(world, client)
        lista_otro = await _create(client, h_otro, name="Del otro")
        anadida = await _add(client, h_otro, lista_otro["id"], track, revision=lista_otro["revision"])
        assert anadida.status_code == 201
        await _set_asset_state(world, track, "missing")

        _uid, h = await _login(world, client)
        playlist = await _create(client, h)
        antes = await _item_count(world)
        ajena = await _add(client, h, playlist["id"], track, revision=playlist["revision"])
        inexistente = await _add(
            client, h, playlist["id"], uuid.uuid4(), revision=playlist["revision"]
        )
        crear_ajena = await client.post(
            _PATH, json={"name": "X", "initial_track_id": str(track)}, headers=h
        )
        despues = await _item_count(world)

    for respuesta in (ajena, inexistente, crear_ajena):
        assert respuesta.status_code == 422, respuesta.text
    assert _without_request_id(ajena.json()) == _without_request_id(inexistente.json())
    assert ajena.json()["code"] == "playlist.unknown_track"
    assert despues == antes


async def test_pista_fusionada_con_album_no_se_puede_anadir(world: World) -> None:
    track = await _in_album_without_audio(world)
    superviviente = await world.track()
    async with world.engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :s WHERE id = :t"),
            {"s": superviviente, "t": track},
        )
    async with _client() as client:
        _uid, h = await _login(world, client)
        playlist = await _create(client, h)
        anadir = await _add(client, h, playlist["id"], track, revision=playlist["revision"])

    assert anadir.status_code == 422, anadir.text
    assert anadir.json()["code"] == "playlist.unknown_track"
    assert await _item_count(world) == 0


async def test_la_ingesta_de_escuchas_sigue_rechazando_la_pista_de_album_sin_audio(
    world: World,
) -> None:
    track = await _in_album_without_audio(world)
    cuerpo = {
        "items": [
            {
                "client_listen_id": str(uuid.uuid4()),
                "track_id": str(track),
                "started_at": datetime.now(timezone.utc).isoformat(),
                "played_ms": 200000,
                "duration_ms": 200000,
            }
        ]
    }
    async with _client() as client:
        _uid, h = await _login(world, client)
        respuesta = await client.post("/api/v1/me/listens", json=cuerpo, headers=h)

    assert respuesta.status_code == 200, respuesta.text
    resultado = respuesta.json()["results"][0]
    assert resultado["status"] == "rejected"
    assert resultado["reason"] == "unknown_track"


async def test_patch_vacio_da_422_con_detalle_propio_y_no_escribe(world: World) -> None:
    async with _client() as client:
        _uid, h = await _login(world, client)
        playlist = await _create(client, h)
        response = await client.patch(
            f"{_PATH}/{playlist['id']}", json={}, headers={**h, **_etag(playlist["revision"])}
        )
        assert response.status_code == 422
        assert "al menos un campo" in response.json()["detail"]


async def test_valores_convertidos_de_allow_duplicate_y_to_index_dan_422(world: World) -> None:
    track = await _visible_track(world)
    async with _client() as client:
        _uid, h = await _login(world, client)
        playlist = await _create(client, h)
        added = await _add(client, h, playlist["id"], track, revision=playlist["revision"])
        for bad in ("yes", 1, "true"):
            response = await _add(client, h, playlist["id"], track, allow_duplicate=bad)
            assert response.status_code == 422, bad
        move = await client.post(
            f"{_PATH}/{playlist['id']}/items/{added.json()['item_id']}/move",
            json={"to_index": "0"},
            headers={**h, **_etag(added.json()["revision"])},
        )
        assert move.status_code == 422


async def test_el_detalle_trae_el_like_del_solicitante_y_no_el_de_otro(world: World) -> None:
    liked = await _visible_track(world)
    other = await _visible_track(world)
    async with _client() as client:
        a_id, a = await _login(world, client)
        _b_id, b = await _login(world, client)
        await world.like(a_id, liked)
        details = {}
        for name, headers in (("a", a), ("b", b)):
            playlist = await _create(client, headers)
            added = await _add(client, headers, playlist["id"], liked, revision=playlist["revision"])
            await _add(client, headers, playlist["id"], other, revision=added.json()["revision"])
            details[name] = await _detail(client, headers, playlist["id"])
    rows_a = {i["row"]["track"]["id"]: i["row"]["user_state"] for i in details["a"]["items"]}
    rows_b = {i["row"]["track"]["id"]: i["row"]["user_state"] for i in details["b"]["items"]}
    assert rows_a[str(liked)]["is_liked"] is True
    assert rows_a[str(liked)]["added_at"].endswith("Z")
    assert rows_a[str(other)]["is_liked"] is False
    assert rows_a[str(other)]["in_library"] is True  # está en su playlist viva
    assert all(state["is_liked"] is False for state in rows_b.values())
