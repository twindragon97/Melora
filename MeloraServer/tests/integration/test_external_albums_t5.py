"""Albumes externos guardados (M10 T5; S19') contra PostgreSQL real (`melora_ci`).

Sin fusion de identidad para albumes y nada escrito en el catalogo (D-207).
"""

from __future__ import annotations

import os
import uuid

import pytest

from melora.data.migrate import apply_migrations
from melora.identity.user_deletion import delete_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.providers.catalog import AlbumDetail, ArtistRef
from melora.providers.errors import RateLimited, UpstreamUnavailable
from tests.integration.test_external_artists_t4 import _TRUNCATE, _call, _owner, _session
from tests.integration.virtual_artwork_shape import assert_pending_virtual_artwork

_EXTERNAL = "/api/v1/me/library/external-albums"
_SUMMARY = "/api/v1/me/library/summary"
_CATALOG_TABLES = ("album", "album_track", "track", "artist", "track_recording", "audio_asset")


def _album_id(letter: str) -> str:
    return "MPREb_" + letter * 8


class _Provider:
    """Doble de proveedor: `get_album` devuelve el `AlbumDetail` de `albums` o falla."""

    def __init__(self, albums: dict[str, AlbumDetail] | None = None, error: Exception | None = None):
        self._albums = albums or {}
        self._error = error
        self.calls: list[str] = []

    async def get_album(self, browse_id: str):
        self.calls.append(browse_id)
        if self._error is not None:
            raise self._error
        return self._albums.get(browse_id) or _detail(browse_id)

    async def search_tracks(self, query, *, limit, kind=None):
        return ()

    async def search_artists(self, query, *, limit):
        return ()

    async def search_albums(self, query, *, limit):
        return ()

    async def get_artist(self, browse_id, *, language: str = "en"):
        return None

    async def aclose(self) -> None:
        return None


def _detail(
    browse_id: str,
    title: str = "Titulo Del Proveedor",
    artists: tuple[str, ...] = ("Artista Uno", "Artista Dos"),
) -> AlbumDetail:
    return AlbumDetail(
        browse_id=browse_id,
        title=title,
        artists=tuple(ArtistRef(name) for name in artists),
        year=2020,
        tracks=(),
    )


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner(test_db_env, _TRUNCATE)
    await _owner(test_db_env, "TRUNCATE audit_event, user_tombstone")
    yield
    await _owner(test_db_env, _TRUNCATE)


async def _count_saves(settings: Settings) -> int:
    return (await _owner(settings, "SELECT count(*) FROM saved_external_album"))[0][0]


async def _catalog_counts(settings: Settings) -> dict[str, int]:
    return {
        table: (await _owner(settings, f"SELECT count(*) FROM {table}"))[0][0]
        for table in _CATALOG_TABLES
    }


def _app(provider: _Provider) -> object:
    return create_app(catalog_provider_factory=lambda: provider)


async def _put(app, headers, letter="a"):
    return await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _album_id(letter)})


# --- 1. Guardar, volver a guardar, quitar, listar, aislamiento ---------------


async def test_guardar_nuevo_usa_el_titulo_y_el_primer_artista_del_proveedor_y_repetir_no_llama(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = _app(provider)
    _, headers = await _session(test_db_env, app)

    first = await _call(
        app, "PUT", _EXTERNAL, headers,
        params={"browse_id": _album_id("a"), "title": "Del Cliente"},
    )
    second = await _put(app, headers)
    listed = (await _call(app, "GET", _EXTERNAL, headers)).json()

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["saved_at"] == first.json()["saved_at"]
    assert provider.calls == [_album_id("a")]
    # D-252: sin imagen del proveedor, la carátula sale como id virtual pendiente.
    (saved,) = listed["items"]
    assert_pending_virtual_artwork(saved["album"].pop("artwork"))
    assert saved == {
        "saved_at": first.json()["saved_at"],
        "album": {
            "provider": "youtube_music",
            "browse_id": _album_id("a"),
            "title": "Titulo Del Proveedor",
            "artist_name": "Artista Uno",
        },
    }


async def test_quitar_lo_borra_de_la_lista_y_del_resumen(test_db_env: Settings) -> None:
    app = _app(_Provider())
    _, headers = await _session(test_db_env, app)
    await _put(app, headers)
    assert (await _call(app, "GET", _SUMMARY, headers)).json()["saved_external_albums"] == 1

    deleted = await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": _album_id("a")})
    listed = await _call(app, "GET", _EXTERNAL, headers)
    summary = await _call(app, "GET", _SUMMARY, headers)

    assert deleted.status_code == 204
    assert listed.json()["items"] == []
    assert summary.json()["saved_external_albums"] == 0


async def test_la_lista_pagina_con_cursor_sin_repetir_ni_perder(test_db_env: Settings) -> None:
    app = _app(_Provider())
    _, headers = await _session(test_db_env, app)
    letters = ["a", "b", "c"]
    for letter in letters:
        assert (await _put(app, headers, letter)).status_code == 200

    page_one = (await _call(app, "GET", _EXTERNAL, headers, params={"limit": 2})).json()
    assert len(page_one["items"]) == 2
    assert page_one["next_cursor"] is not None
    page_two = (
        await _call(
            app, "GET", _EXTERNAL, headers,
            params={"limit": 2, "cursor": page_one["next_cursor"]},
        )
    ).json()

    items = page_one["items"] + page_two["items"]
    assert sorted(item["album"]["browse_id"] for item in items) == sorted(
        _album_id(letter) for letter in letters
    )
    assert len(page_two["items"]) == 1
    assert page_two["next_cursor"] is None
    dates = [item["saved_at"] for item in items]
    assert dates == sorted(dates, reverse=True)


async def test_otro_usuario_no_ve_ni_comparte_lo_guardado(test_db_env: Settings) -> None:
    provider = _Provider()
    app = _app(provider)
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    await _put(app, headers_a)

    of_b = await _call(app, "GET", _EXTERNAL, headers_b)
    summary_b = await _call(app, "GET", _SUMMARY, headers_b)
    await _call(app, "DELETE", _EXTERNAL, headers_b, params={"browse_id": _album_id("a")})
    of_a = await _call(app, "GET", _EXTERNAL, headers_a)
    again = await _put(app, headers_b)

    assert of_b.json()["items"] == []
    assert summary_b.json()["saved_external_albums"] == 0
    assert len(of_a.json()["items"]) == 1
    assert again.status_code == 200
    # B no tiene fila propia: el proveedor se consulta otra vez.
    assert provider.calls == [_album_id("a"), _album_id("a")]


async def test_borrar_al_usuario_borra_sus_albumes_guardados(test_db_env: Settings) -> None:
    app = _app(_Provider())
    user_a, headers_a = await _session(test_db_env, app)
    username_a = (
        await _owner(test_db_env, "SELECT username FROM app_user WHERE id = :u", {"u": user_a})
    )[0][0]
    _, headers_b = await _session(test_db_env, app)
    await _put(app, headers_a)
    await _put(app, headers_b)
    assert await _count_saves(test_db_env) == 2

    await delete_user(
        test_db_env, Keyring(active_version=1, keys_by_version={1: os.urandom(32)}), username_a
    )

    assert await _count_saves(test_db_env) == 1


# --- 2. Un fallo no escribe nada ---------------------------------------------


async def test_proveedor_limitado_da_429_con_retry_after_y_no_escribe(
    test_db_env: Settings,
) -> None:
    app = _app(_Provider(error=RateLimited("x")))
    _, headers = await _session(test_db_env, app)

    response = await _put(app, headers)

    assert response.status_code == 429
    assert response.json()["code"] == "external.rate_limited"
    assert int(response.headers["Retry-After"]) > 0
    assert await _count_saves(test_db_env) == 0


async def test_proveedor_caido_da_503_y_no_escribe(test_db_env: Settings) -> None:
    app = _app(_Provider(error=UpstreamUnavailable("x")))
    _, headers = await _session(test_db_env, app)

    response = await _put(app, headers)

    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert await _count_saves(test_db_env) == 0


@pytest.mark.parametrize("title", ["   ", "t" * 501])
async def test_titulo_vacio_o_demasiado_largo_da_503_y_no_escribe(
    test_db_env: Settings, title: str
) -> None:
    app = _app(_Provider({_album_id("a"): _detail(_album_id("a"), title=title)}))
    _, headers = await _session(test_db_env, app)

    response = await _put(app, headers)

    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert await _count_saves(test_db_env) == 0


@pytest.mark.parametrize("browse_id", ["MPREb_", "UC" + "a" * 22, "MPREb_a b"])
async def test_browse_id_mal_formado_da_422_sin_llamar_al_proveedor(
    test_db_env: Settings, browse_id: str
) -> None:
    provider = _Provider()
    app = _app(provider)
    _, headers = await _session(test_db_env, app)

    put = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": browse_id})
    delete = await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": browse_id})

    assert put.status_code == delete.status_code == 422
    assert provider.calls == []
    assert await _count_saves(test_db_env) == 0


async def test_put_con_cuerpo_da_413_sin_llamar_al_proveedor(test_db_env: Settings) -> None:
    provider = _Provider()
    app = _app(provider)
    _, headers = await _session(test_db_env, app)

    response = await _call(
        app, "PUT", _EXTERNAL, headers, params={"browse_id": _album_id("a")}, content=b"{}"
    )

    assert response.status_code == 413
    assert provider.calls == []
    assert await _count_saves(test_db_env) == 0


# --- 3. artist_name ----------------------------------------------------------


@pytest.mark.parametrize(
    ("artists", "expected"),
    [
        pytest.param((), None, id="sin-artistas"),
        pytest.param(("   ",), None, id="en-blanco"),
        pytest.param(("a" * 501,), None, id="demasiado-largo"),
        pytest.param(("  Con Espacios  ", "Otro"), "Con Espacios", id="recortado"),
    ],
)
async def test_artist_name_es_el_primer_artista_recortado_o_null(
    test_db_env: Settings, artists: tuple[str, ...], expected: str | None
) -> None:
    app = _app(_Provider({_album_id("a"): _detail(_album_id("a"), artists=artists)}))
    _, headers = await _session(test_db_env, app)

    response = await _put(app, headers)
    listed = (await _call(app, "GET", _EXTERNAL, headers)).json()

    assert response.status_code == 200
    assert listed["items"][0]["album"]["artist_name"] == expected
    assert listed["items"][0]["album"]["title"] == "Titulo Del Proveedor"


# --- 4. Pagina externa del album ---------------------------------------------


def _page(browse_id: str) -> str:
    return f"/api/v1/external/albums/{browse_id}"


async def test_pagina_externa_guardado_y_no_guardado(test_db_env: Settings) -> None:
    app = _app(_Provider())
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    put = await _put(app, headers_a)

    saved = (await _call(app, "GET", _page(_album_id("a")), headers_a)).json()
    other = (await _call(app, "GET", _page(_album_id("a")), headers_b)).json()

    assert saved["user_state"] == {"is_saved": True, "saved_at": put.json()["saved_at"]}
    assert "save_album" in saved["available_actions"]
    assert other["user_state"] == {"is_saved": False, "saved_at": None}


async def test_pagina_externa_degradada_no_lleva_user_state(test_db_env: Settings) -> None:
    app = _app(_Provider(error=UpstreamUnavailable("x")))
    _, headers = await _session(test_db_env, app)

    page = (await _call(app, "GET", _page(_album_id("a")), headers)).json()

    assert page["album"] is None
    assert "user_state" not in page
    assert "available_actions" not in page


async def test_pagina_externa_sin_permiso_no_anuncia_save_album(test_db_env: Settings) -> None:
    app = _app(_Provider())
    user_id, headers = await _session(test_db_env, app)
    await _owner(
        test_db_env,
        "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
        "VALUES (:u, 'library.manage.own', false, now())",
        {"u": user_id},
    )

    page = (await _call(app, "GET", _page(_album_id("a")), headers)).json()
    forbidden = await _put(app, headers)

    assert "save_album" not in page["available_actions"]
    assert forbidden.status_code == 403
    assert await _count_saves(test_db_env) == 0


# --- 5. El catalogo no se toca (D-207) ---------------------------------------


async def test_guardar_y_quitar_un_album_externo_no_escribe_en_el_catalogo(
    test_db_env: Settings,
) -> None:
    app = _app(_Provider())
    _, headers = await _session(test_db_env, app)
    before = await _catalog_counts(test_db_env)

    await _put(app, headers, "a")
    await _put(app, headers, "b")
    await _call(app, "GET", _page(_album_id("a")), headers)
    await _call(app, "GET", _EXTERNAL, headers)
    await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": _album_id("a")})

    assert await _count_saves(test_db_env) == 1
    assert await _catalog_counts(test_db_env) == before
