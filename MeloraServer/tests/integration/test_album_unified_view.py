"""`GET /api/v1/albums/{ref}` (vista unica de album; `unified-album-view.md` §2.2-§2.4) en `melora_ci`.

Copias sembradas con el PUT real de guardado (como `test_external_albums_t5`). El album «solo del
servidor» es una copia a la que se le quita su `album_provider_ref`.
"""

from __future__ import annotations

import pytest

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_external_albums_t5 import (
    _EXTERNAL,
    _album_id,
    _app,
    _Provider,
    _put,
    _revoke_downloads,
    _three_positions,
)
from tests.integration.test_external_artists_t4 import _TRUNCATE, _call, _owner, _session

_TABLES = ("album", "album_track", "track", "album_provider_ref")


def _url(ref: str) -> str:
    return f"/api/v1/albums/{ref}"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner(test_db_env, _TRUNCATE)
    await _owner(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    yield
    await _owner(test_db_env, _TRUNCATE)


async def _counts(settings: Settings) -> dict[str, int]:
    return {t: (await _owner(settings, f"SELECT count(*) FROM {t}"))[0][0] for t in _TABLES}


async def _world(settings: Settings, users: int = 1):
    provider = _Provider({_album_id("a"): _three_positions(_album_id("a"))})
    app = _app(provider)
    sessions = [await _session(settings, app) for _ in range(users)]
    return provider, app, sessions


async def _copy(app, headers) -> str:
    put = await _put(app, headers)
    assert put.status_code == 200, put.text
    return put.json()["album_id"]


def _contains_key(value, key: str) -> bool:
    if isinstance(value, dict):
        return key in value or any(_contains_key(v, key) for v in value.values())
    if isinstance(value, list):
        return any(_contains_key(v, key) for v in value)
    return False


# --- 1. Referencia invalida ----------------------------------------------------


@pytest.mark.parametrize("ref", ["foo", "ytm:bad", "yt:MPREb_x"])
async def test_ref_invalida_da_404_sin_proveedor(test_db_env: Settings, ref: str) -> None:
    provider, app, [(_, headers)] = await _world(test_db_env)

    response = await _call(app, "GET", _url(ref), headers)

    assert response.status_code == 404
    assert response.json()["code"] == "album.invalid_ref"
    assert provider.calls == []


# --- 2-3. Copia por UUID y por ytm: --------------------------------------------


async def test_uuid_de_copia_se_sirve_como_copia_sin_proveedor(test_db_env: Settings) -> None:
    provider, app, [(_, headers)] = await _world(test_db_env)
    album_id = await _copy(app, headers)
    calls = list(provider.calls)

    response = await _call(app, "GET", _url(album_id), headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "copy"
    assert body["album"]["canonical_ref"] == "ytm:" + _album_id("a")
    assert body["album"]["album_id"] == album_id
    assert body["track_list"] == {
        "kind": "external_album",
        "id": _album_id("a"),
        "supports_bulk_download": True,
        "revision": None,
    }
    assert provider.calls == calls


async def test_ytm_con_copia_da_el_mismo_cuerpo_sin_proveedor(test_db_env: Settings) -> None:
    provider, app, [(_, headers)] = await _world(test_db_env)
    album_id = await _copy(app, headers)
    calls = list(provider.calls)

    by_uuid = (await _call(app, "GET", _url(album_id), headers)).json()
    by_ytm = await _call(app, "GET", _url("ytm:" + _album_id("a")), headers)

    assert by_ytm.status_code == 200
    body = by_ytm.json()
    assert body["source"] == "copy"
    assert body["album"]["canonical_ref"] == "ytm:" + _album_id("a")
    assert body == by_uuid
    assert provider.calls == calls


# --- 4. En vivo no escribe -----------------------------------------------------


async def test_ytm_sin_copia_es_vivo_y_no_escribe_en_el_catalogo(test_db_env: Settings) -> None:
    provider, app, [(_, headers)] = await _world(test_db_env)
    before = await _counts(test_db_env)

    response = await _call(app, "GET", _url("ytm:" + _album_id("a")), headers)

    assert response.status_code == 200, response.text
    assert response.json()["source"] == "youtube_music"
    assert provider.calls == [_album_id("a")]
    assert await _counts(test_db_env) == before == dict.fromkeys(_TABLES, 0)


# --- 5. Album solo del servidor ------------------------------------------------


async def _server_only(settings: Settings, app, headers) -> str:
    album_id = await _copy(app, headers)
    await _owner(settings, "DELETE FROM album_provider_ref")
    return album_id


async def test_uuid_sin_copia_es_catalogo(test_db_env: Settings) -> None:
    provider, app, [(_, headers)] = await _world(test_db_env)
    album_id = await _server_only(test_db_env, app, headers)
    calls = list(provider.calls)

    response = await _call(app, "GET", _url(album_id), headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "catalog"
    assert body["track_list"]["kind"] == "album"
    assert body["track_list"]["id"] == album_id
    assert body["album"]["canonical_ref"] == album_id
    assert provider.calls == calls


# --- 6. Estado por usuario -----------------------------------------------------


async def test_cada_usuario_ve_su_propio_is_saved(test_db_env: Settings) -> None:
    _, app, [(_, headers_a), (_, headers_b)] = await _world(test_db_env, users=2)
    album_id = await _copy(app, headers_a)

    seen_a = (await _call(app, "GET", _url(album_id), headers_a)).json()
    seen_b = (await _call(app, "GET", _url(album_id), headers_b)).json()

    assert seen_a["user_state"]["is_saved"] is True
    assert seen_b["user_state"] == {"is_saved": False, "saved_at": None}


# --- 7. Fila marcada -----------------------------------------------------------


async def test_fila_marcada_de_la_copia_solo_dice_no_disponible(test_db_env: Settings) -> None:
    _, app, [(_, headers)] = await _world(test_db_env)
    album_id = await _copy(app, headers)
    await _owner(
        test_db_env, "UPDATE album_track SET upstream_missing_since = now() WHERE track_no = 2"
    )

    response = await _call(app, "GET", _url(album_id), headers)

    body = response.json()
    marked = body["items"][1]
    assert marked["upstream"] == {"available": False}
    assert "upstream_missing_since" not in response.text
    year_month = (await _owner(test_db_env, "SELECT to_char(now(), 'YYYY-MM')"))[0][0]
    assert year_month not in str(marked["upstream"])
    assert not _contains_key(marked["upstream"], "since")
    assert "upstream" not in body["items"][0]


# --- 8. Acciones ---------------------------------------------------------------


async def test_save_album_en_vivo_depende_de_downloads_request(test_db_env: Settings) -> None:
    _, app, [(_, with_permission), (user_b, without_permission)] = await _world(
        test_db_env, users=2
    )
    await _revoke_downloads(test_db_env, user_b)
    ref = _url("ytm:" + _album_id("a"))

    allowed = (await _call(app, "GET", ref, with_permission)).json()
    denied = (await _call(app, "GET", ref, without_permission)).json()

    assert allowed["source"] == denied["source"] == "youtube_music"
    assert "save_album" in allowed["available_actions"]
    assert "save_album" not in denied["available_actions"]


# --- 9. version ----------------------------------------------------------------


async def test_version_es_la_del_estado_de_descargas(test_db_env: Settings) -> None:
    _, app, [(_, headers)] = await _world(test_db_env)
    album_id = await _copy(app, headers)

    copy_body = (await _call(app, "GET", _url(album_id), headers)).json()
    state = await _call(app, "GET", "/api/v1/me/downloads", headers)
    assert state.status_code == 200, state.text
    assert copy_body["version"] == state.json()["version"]

    await _owner(test_db_env, "DELETE FROM album_provider_ref")
    catalog_body = (await _call(app, "GET", _url(album_id), headers)).json()
    assert catalog_body["source"] == "catalog"
    assert catalog_body["version"] == state.json()["version"]


# --- 10. Claves de las filas (§2.4c) -------------------------------------------


async def test_la_fila_de_copia_lleva_todas_las_claves_de_la_de_catalogo(
    test_db_env: Settings,
) -> None:
    # Medido: la fila de la copia (`catalog_row`) añade `track_id` y `video_id` a la del
    # catálogo; ninguna le falta. El cliente las lee con un solo parser (spec §2.4c).
    _, app, [(_, headers)] = await _world(test_db_env)
    album_id = await _copy(app, headers)

    copy_rows = (await _call(app, "GET", _url(album_id), headers)).json()["items"]
    await _owner(test_db_env, "DELETE FROM album_provider_ref")
    catalog_rows = (await _call(app, "GET", _url(album_id), headers)).json()["items"]

    copy_keys, catalog_keys = set(copy_rows[0]), set(catalog_rows[0])
    assert catalog_keys <= copy_keys
    assert copy_keys - catalog_keys <= {"video_id", "track_id"}
