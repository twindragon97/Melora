"""`POST /api/v1/catalog/track-rows/lookup` (M10 v2 S1) contra PostgreSQL real (`melora_ci`).

Solo base de datos: el proveedor doble no debe recibir ninguna llamada.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_external_pages_route import (
    _album,
    _album_path,
    _candidate,
    _client,
    _FakeProvider,
    _get,
    _insert_artist,
    _insert_track,
    _migrated,  # noqa: F401  (fixture autouse)
    _owner_execute,
    _seed,
    _session,
)
from tests.integration.virtual_artwork_shape import assert_pending_virtual_artwork

_PATH = "/api/v1/catalog/track-rows/lookup"
_VISIBLE = "vidVisible1"
_THEIRS = "vidTheirs01"
_UNKNOWN = "vidUnknown1"


async def _lookup(app: object, headers: dict[str, str], body: object) -> httpx.Response:
    async with _client(app) as client:
        return await client.post(_PATH, headers=headers, json=body)


def _without_position(row: dict) -> dict:
    return {key: value for key, value in row.items() if key not in ("item_id", "position")}


async def _seed_two_tracks(settings: Settings) -> dict[str, uuid.UUID]:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        ids["visible"] = await _insert_track(
            connection, artista, "Cancion Zafiro", video_id=_VISIBLE
        )

    await _seed(settings, fill)
    return ids


async def test_id_desconocido_da_null_y_no_llama_al_proveedor(test_db_env: Settings) -> None:
    await _seed_two_tracks(test_db_env)
    provider = _FakeProvider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _lookup(app, headers, {"video_ids": [_UNKNOWN, _VISIBLE]})

    assert response.status_code == 200
    rows = response.json()["rows"]
    assert set(rows) == {_UNKNOWN, _VISIBLE}
    assert rows[_UNKNOWN] is None
    assert rows[_VISIBLE] is not None
    assert provider.calls == []


async def test_la_fila_es_la_misma_que_la_de_la_pagina_del_album(test_db_env: Settings) -> None:
    ids = await _seed_two_tracks(test_db_env)
    provider = _FakeProvider(album=_album(_candidate(_VISIBLE, "Cancion Zafiro")))
    app = create_app(catalog_provider_factory=lambda: provider)
    liker_id, headers = await _session(test_db_env, app)
    await _owner_execute(
        test_db_env,
        f"INSERT INTO track_like (user_id, track_id) VALUES ('{liker_id}', '{ids['visible']}')",
    )

    page_row = (await _get(app, headers, _album_path())).json()["tracks"][0]
    calls_after_page = list(provider.calls)
    lookup_row = (await _lookup(app, headers, {"video_ids": [_VISIBLE]})).json()["rows"][_VISIBLE]

    assert provider.calls == calls_after_page
    assert lookup_row["track_id"] == str(ids["visible"])
    assert lookup_row["video_id"] == _VISIBLE
    assert lookup_row["user_state"]["is_liked"] is True
    assert _without_position(lookup_row) == _without_position(page_row)


async def test_pista_ajena_sin_audio_es_null_para_mi_y_fila_para_su_solicitante(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    requester_id, requester_headers = await _session(test_db_env, app)
    _, other_headers = await _session(test_db_env, app)

    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        ids["theirs"] = await _insert_track(
            connection, artista, "Cancion Ajena", state=None, video_id=_THEIRS,
            requested_by=requester_id,
        )

    await _seed(test_db_env, fill)

    mine = (await _lookup(app, other_headers, {"video_ids": [_THEIRS]})).json()["rows"]
    theirs = (await _lookup(app, requester_headers, {"video_ids": [_THEIRS]})).json()["rows"]

    assert mine == {_THEIRS: None}
    assert theirs[_THEIRS]["track_id"] == str(ids["theirs"])


async def test_el_estado_de_usuario_no_se_filtra_entre_usuarios(test_db_env: Settings) -> None:
    ids = await _seed_two_tracks(test_db_env)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    liker_id, liker_headers = await _session(test_db_env, app)
    _, stranger_headers = await _session(test_db_env, app)
    await _owner_execute(
        test_db_env,
        f"INSERT INTO track_like (user_id, track_id) VALUES ('{liker_id}', '{ids['visible']}')",
    )

    mine = (await _lookup(app, liker_headers, {"video_ids": [_VISIBLE]})).json()["rows"][_VISIBLE]
    theirs = (await _lookup(app, stranger_headers, {"video_ids": [_VISIBLE]})).json()["rows"][
        _VISIBLE
    ]

    assert mine["user_state"]["is_liked"] is True
    assert theirs["user_state"] == {"is_liked": False, "in_library": False, "added_at": None}


async def test_la_fila_del_lookup_lleva_caratula_o_id_virtual(test_db_env: Settings) -> None:
    """F20: el cliente sustituye la fila de la página por ésta; sin carátula la pisaría."""
    cover_id = uuid.uuid4()

    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        with_art = await _insert_track(connection, artista, "Con", video_id=_VISIBLE)
        await _insert_track(connection, artista, "Sin", video_id=_THEIRS)
        await connection.execute(
            text(
                "INSERT INTO artwork (id, kind, state, content_hash) "
                "VALUES (:id, 'cover', 'available', :h)"
            ),
            {"id": cover_id, "h": uuid.uuid4().hex * 2},
        )
        await connection.execute(
            text("UPDATE track SET artwork_id = :a WHERE id = :t"),
            {"a": cover_id, "t": with_art},
        )

    await _seed(test_db_env, fill)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    _, headers = await _session(test_db_env, app)

    response = await _lookup(app, headers, {"video_ids": [_VISIBLE, _THEIRS]})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"version", "rows"}
    covered = body["rows"][_VISIBLE]["track"]["artwork"]
    assert covered["state"] == "available"
    assert covered["artwork_id"] == str(cover_id)
    assert covered["url"]
    assert_pending_virtual_artwork(body["rows"][_THEIRS]["track"]["artwork"])


_BAD_BODIES = [
    pytest.param({"video_ids": []}, id="vacia"),
    pytest.param({"video_ids": [f"abcdefgh{i:03d}" for i in range(201)]}, id="mas-de-200"),
    pytest.param({"video_ids": [_VISIBLE, _VISIBLE]}, id="repetidos"),
    pytest.param({"video_ids": ["corto"]}, id="demasiado-corto"),
    pytest.param({"video_ids": ["abcdefghijkl"]}, id="demasiado-largo"),
    pytest.param({"video_ids": ["abcdefgh.jk"]}, id="caracter-no-permitido"),
    pytest.param({"video_ids": ["abcdefghijk\n"]}, id="salto-de-linea-final"),
    pytest.param({"video_ids": [123]}, id="no-es-texto"),
    pytest.param({}, id="sin-campo"),
    pytest.param({"video_ids": [_VISIBLE], "extra": 1}, id="campo-extra"),
]


@pytest.mark.parametrize("body", _BAD_BODIES)
async def test_cuerpo_invalido_da_422_sin_llamar_al_proveedor(
    test_db_env: Settings, body: dict
) -> None:
    provider = _FakeProvider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _lookup(app, headers, body)

    assert response.status_code == 422
    assert provider.calls == []


async def test_200_ids_distintos_es_el_limite_valido(test_db_env: Settings) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    _, headers = await _session(test_db_env, app)
    ids = [f"abcdefgh{i:03d}" for i in range(200)]

    response = await _lookup(app, headers, {"video_ids": ids})

    assert response.status_code == 200
    assert response.json()["rows"] == {video_id: None for video_id in ids}


async def test_sin_sesion_da_401(test_db_env: Settings) -> None:
    provider = _FakeProvider()
    app = create_app(catalog_provider_factory=lambda: provider)

    response = await _lookup(app, {}, {"video_ids": [_VISIBLE]})

    assert response.status_code == 401
    assert provider.calls == []
