"""Albumes externos guardados (M10 T5; S19'; D-257) contra PostgreSQL real (`melora_ci`).

Guardar un album nuevo crea su copia en el catalogo y un `saved_album` (D-257); quitarlo borra
el `saved_album` y las filas heredadas, nunca la copia. `GET /external-albums` y el resumen
solo listan filas heredadas (R9).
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
from melora.providers.catalog import (
    MUSIC_VIDEO_TYPE,
    OFFICIAL_AUDIO_VIDEO_TYPE,
    AlbumDetail,
    ArtistRef,
    CandidateTrack,
)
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
    tracks: tuple[CandidateTrack, ...] | None = None,
) -> AlbumDetail:
    track = CandidateTrack(
        video_id="vid_" + browse_id[-8:],
        title="Cancion Uno",
        artists=(ArtistRef(name="Artista Uno", provider_id="UC" + "x" * 22),),
        duration_s=200,
        video_type=OFFICIAL_AUDIO_VIDEO_TYPE,
    )
    return AlbumDetail(
        browse_id=browse_id,
        title=title,
        artists=tuple(ArtistRef(name) for name in artists),
        year=2020,
        tracks=tracks if tracks is not None else (track,),
    )


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner(test_db_env, _TRUNCATE)
    await _owner(test_db_env, "TRUNCATE audit_event, user_tombstone")
    yield
    await _owner(test_db_env, _TRUNCATE)


async def _count_saves(settings: Settings) -> int:
    """Guardados en la biblioteca normal (`saved_album`)."""
    return (await _owner(settings, "SELECT count(*) FROM saved_album"))[0][0]


async def _count_legacy(settings: Settings) -> int:
    return (await _owner(settings, "SELECT count(*) FROM saved_external_album"))[0][0]


async def _seed_legacy(settings: Settings, user_id, letter: str, minutes_ago: int = 0) -> None:
    await _owner(
        settings,
        "INSERT INTO saved_external_album (id, user_id, provider, browse_id, title, artist_name, "
        "saved_at) VALUES (gen_random_uuid(), :u, 'youtube_music', :b, 'Heredado', 'Viejo', "
        "now() - make_interval(mins => :m))",
        {"u": user_id, "b": _album_id(letter), "m": minutes_ago},
    )


async def _revoke_downloads(settings: Settings, user_id) -> None:
    await _owner(
        settings,
        "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
        "VALUES (:u, 'downloads.request', false, now())",
        {"u": user_id},
    )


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


async def test_guardar_nuevo_crea_la_copia_y_repetir_o_otro_usuario_no_llama_al_proveedor(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = _app(provider)
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)

    first = await _call(
        app, "PUT", _EXTERNAL, headers_a,
        params={"browse_id": _album_id("a"), "title": "Del Cliente"},
    )
    second = await _put(app, headers_a)
    of_b = await _put(app, headers_b)

    assert first.status_code == second.status_code == of_b.status_code == 200
    assert second.json() == first.json()
    assert of_b.json()["album_id"] == first.json()["album_id"]
    assert provider.calls == [_album_id("a")]
    (album,) = await _owner(
        test_db_env,
        "SELECT a.id, a.title, ar.name FROM album a JOIN artist ar ON ar.id = a.primary_artist_id",
    )
    assert str(album[0]) == first.json()["album_id"]
    assert tuple(album[1:]) == ("Titulo Del Proveedor", "Artista Uno")
    assert await _count_saves(test_db_env) == 2
    assert await _count_legacy(test_db_env) == 0


async def test_quitar_borra_el_guardado_y_conserva_la_copia(test_db_env: Settings) -> None:
    app = _app(_Provider())
    _, headers = await _session(test_db_env, app)
    await _put(app, headers)
    assert await _count_saves(test_db_env) == 1

    deleted = await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": _album_id("a")})

    assert deleted.status_code == 204
    assert await _count_saves(test_db_env) == 0
    assert (await _owner(test_db_env, "SELECT count(*) FROM album"))[0][0] == 1
    assert (await _owner(test_db_env, "SELECT count(*) FROM album_provider_ref"))[0][0] == 1


async def test_quitar_tambien_borra_la_fila_heredada_y_la_lista_heredada_sigue_funcionando(
    test_db_env: Settings,
) -> None:
    app = _app(_Provider())
    user_id, headers = await _session(test_db_env, app)
    await _seed_legacy(test_db_env, user_id, "a")
    await _seed_legacy(test_db_env, user_id, "b", minutes_ago=5)

    listed = (await _call(app, "GET", _EXTERNAL, headers)).json()
    summary = (await _call(app, "GET", _SUMMARY, headers)).json()
    assert sorted(i["album"]["browse_id"] for i in listed["items"]) == [
        _album_id("a"), _album_id("b")
    ]
    assert summary["saved_external_albums"] == 2

    deleted = await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": _album_id("a")})
    listed = (await _call(app, "GET", _EXTERNAL, headers)).json()
    summary = (await _call(app, "GET", _SUMMARY, headers)).json()

    assert deleted.status_code == 204
    assert [i["album"]["browse_id"] for i in listed["items"]] == [_album_id("b")]
    assert summary["saved_external_albums"] == 1


async def test_un_guardado_nuevo_no_aparece_en_la_lista_heredada(test_db_env: Settings) -> None:
    app = _app(_Provider())
    _, headers = await _session(test_db_env, app)
    await _put(app, headers)

    listed = (await _call(app, "GET", _EXTERNAL, headers)).json()
    summary = (await _call(app, "GET", _SUMMARY, headers)).json()

    assert listed["items"] == []
    assert summary["saved_external_albums"] == 0


async def test_la_lista_heredada_pagina_con_cursor_sin_repetir_ni_perder(
    test_db_env: Settings,
) -> None:
    app = _app(_Provider())
    user_id, headers = await _session(test_db_env, app)
    letters = ["a", "b", "c"]
    for minutes, letter in enumerate(letters):
        await _seed_legacy(test_db_env, user_id, letter, minutes_ago=minutes)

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


async def test_otro_usuario_no_ve_lo_guardado_pero_comparte_la_copia(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = _app(provider)
    user_a, headers_a = await _session(test_db_env, app)
    user_b, headers_b = await _session(test_db_env, app)
    first = await _put(app, headers_a)

    await _call(app, "DELETE", _EXTERNAL, headers_b, params={"browse_id": _album_id("a")})
    rows_a = await _owner(test_db_env, "SELECT user_id FROM saved_album")
    assert [r[0] for r in rows_a] == [user_a]
    again = await _put(app, headers_b)

    assert again.status_code == 200
    assert again.json()["album_id"] == first.json()["album_id"]
    assert provider.calls == [_album_id("a")]
    rows = await _owner(test_db_env, "SELECT user_id FROM saved_album")
    assert {r[0] for r in rows} == {user_a, user_b}


async def test_borrar_al_usuario_borra_sus_albumes_guardados_y_conserva_la_copia(
    test_db_env: Settings,
) -> None:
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
    assert (await _owner(test_db_env, "SELECT count(*) FROM album"))[0][0] == 1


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


# --- 3. Album no importable y permisos ---------------------------------------


@pytest.mark.parametrize(
    "detail",
    [
        pytest.param(_detail(_album_id("a"), title="   "), id="titulo-en-blanco"),
        pytest.param(_detail(_album_id("a"), artists=()), id="sin-artistas"),
        pytest.param(_detail(_album_id("a"), tracks=()), id="sin-posiciones"),
    ],
)
async def test_album_no_importable_da_422_y_no_escribe(
    test_db_env: Settings, detail: AlbumDetail
) -> None:
    app = _app(_Provider({_album_id("a"): detail}))
    _, headers = await _session(test_db_env, app)

    response = await _put(app, headers)

    assert response.status_code == 422
    assert response.json()["code"] == "library.album_not_importable"
    assert await _count_saves(test_db_env) == 0
    assert await _catalog_counts(test_db_env) == dict.fromkeys(_CATALOG_TABLES, 0)


async def test_copia_nueva_sin_downloads_request_da_403_y_no_llama_al_proveedor(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = _app(provider)
    user_id, headers = await _session(test_db_env, app)
    await _revoke_downloads(test_db_env, user_id)

    response = await _put(app, headers)

    assert response.status_code == 403
    assert provider.calls == []
    assert await _count_saves(test_db_env) == 0


async def test_copia_existente_se_guarda_sin_downloads_request(test_db_env: Settings) -> None:
    provider = _Provider()
    app = _app(provider)
    _, headers_a = await _session(test_db_env, app)
    user_b, headers_b = await _session(test_db_env, app)
    await _put(app, headers_a)
    await _revoke_downloads(test_db_env, user_b)

    response = await _put(app, headers_b)

    assert response.status_code == 200
    assert provider.calls == [_album_id("a")]
    assert await _count_saves(test_db_env) == 2


# --- 4. Pagina externa del album ---------------------------------------------


def _page(browse_id: str) -> str:
    return f"/api/v1/albums/ytm:{browse_id}"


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


async def test_pagina_externa_degradada_lleva_el_estado_de_guardado_de_la_base(
    test_db_env: Settings,
) -> None:
    # S-2 de la revisión de la vista única: con YouTube Music caído, el estado de guardado y
    # las acciones se leen de la base, como en una página buena; nada se guardó aquí.
    app = _app(_Provider(error=UpstreamUnavailable("x")))
    _, headers = await _session(test_db_env, app)

    page = (await _call(app, "GET", _page(_album_id("a")), headers)).json()

    assert page["album"] is None
    assert page["items"] == []
    assert page["available_actions"] == ["save_album"]
    assert page["user_state"] == {"is_saved": False, "saved_at": None}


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


# --- 5. La copia del catalogo (D-257) ----------------------------------------


async def test_guardar_escribe_la_copia_y_quitar_la_conserva(test_db_env: Settings) -> None:
    app = _app(_Provider())
    _, headers = await _session(test_db_env, app)
    assert set((await _catalog_counts(test_db_env)).values()) == {0}

    await _put(app, headers, "a")
    await _call(app, "GET", _page(_album_id("a")), headers)
    await _call(app, "GET", _EXTERNAL, headers)
    after_save = await _catalog_counts(test_db_env)
    await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": _album_id("a")})

    assert after_save["album"] == 1
    assert after_save["album_track"] == 1
    assert after_save["track"] == 1
    assert after_save["artist"] >= 1
    assert after_save["track_recording"] == 1
    assert await _count_saves(test_db_env) == 0
    assert await _catalog_counts(test_db_env) == after_save
    audit = await _owner(
        test_db_env,
        "SELECT count(*) FROM audit_event WHERE action = 'catalog.album_import.created'",
    )
    assert audit[0][0] == 1


# --- 6. La pagina servida desde la copia (S4a, D-257.3) -----------------------


def _three_positions(browse_id: str) -> AlbumDetail:
    """Tres posiciones: dos de audio oficial (ATV) y un videoclip (OMV)."""
    kinds = (OFFICIAL_AUDIO_VIDEO_TYPE, MUSIC_VIDEO_TYPE, OFFICIAL_AUDIO_VIDEO_TYPE)
    tracks = tuple(
        CandidateTrack(
            video_id=f"copyvid{n:04d}"[:11],
            title=f"Cancion {n}",
            artists=(ArtistRef(name="Artista Uno", provider_id="UC" + "x" * 22),),
            duration_s=200 + n,
            video_type=kind,
        )
        for n, kind in enumerate(kinds, start=1)
    )
    return _detail(browse_id, tracks=tracks)


_VIDEO_IDS = ["copyvid0001", "copyvid0002", "copyvid0003"]


async def _copy_page(app, headers, letter="a") -> dict:
    response = await _call(app, "GET", _page(_album_id(letter)), headers)
    assert response.status_code == 200
    return response.json()


async def test_copia_recien_importada_sin_audio_muestra_todas_las_posiciones_en_orden(
    test_db_env: Settings,
) -> None:
    provider = _Provider({_album_id("a"): _three_positions(_album_id("a"))})
    app = _app(provider)
    _, headers = await _session(test_db_env, app)
    await _put(app, headers)
    assert (await _owner(test_db_env, "SELECT count(*) FROM audio_asset"))[0][0] == 0

    page = await _copy_page(app, headers)

    assert [row["video_id"] for row in page["items"]] == _VIDEO_IDS
    assert [row["item_id"] for row in page["items"]] == [
        "external-album-1", "external-album-2", "external-album-3"
    ]


async def test_pagina_desde_la_copia_no_llama_al_proveedor_y_lleva_el_album(
    test_db_env: Settings,
) -> None:
    provider = _Provider({_album_id("a"): _three_positions(_album_id("a"))})
    app = _app(provider)
    _, headers = await _session(test_db_env, app)
    put = await _put(app, headers)
    assert provider.calls == [_album_id("a")]

    page = await _copy_page(app, headers)

    assert provider.calls == [_album_id("a")]
    assert page["external"]["status"] == "ok"
    assert page["album"]["album_id"] == put.json()["album_id"]
    assert page["album"]["browse_id"] == _album_id("a")
    assert page["album"]["year"] == 2020
    assert [a["name"] for a in page["album"]["artists"]] == ["Artista Uno"]


async def test_posicion_marcada_sale_no_disponible_y_sin_descarga_y_sin_fecha(
    test_db_env: Settings,
) -> None:
    provider = _Provider({_album_id("a"): _three_positions(_album_id("a"))})
    app = _app(provider)
    _, headers = await _session(test_db_env, app)
    await _put(app, headers)
    before = await _copy_page(app, headers)
    assert all("download" in row["available_actions"] for row in before["items"])
    await _owner(
        test_db_env,
        "UPDATE album_track SET upstream_missing_since = now() WHERE track_no = 2",
    )

    response = await _call(app, "GET", _page(_album_id("a")), headers)
    page = response.json()

    marked = page["items"][1]
    assert marked["upstream"] == {"available": False}
    assert "download" not in marked["available_actions"]
    for other in (page["items"][0], page["items"][2]):
        assert "upstream" not in other
        assert "download" in other["available_actions"]
    year_month = (await _owner(test_db_env, "SELECT to_char(now(), 'YYYY-MM')"))[0][0]
    assert year_month not in str(marked["upstream"])
    assert "upstream_missing_since" not in response.text


async def test_resumen_de_la_copia_excluye_la_posicion_marcada_sin_audio(
    test_db_env: Settings,
) -> None:
    provider = _Provider({_album_id("a"): _three_positions(_album_id("a"))})
    app = _app(provider)
    _, headers = await _session(test_db_env, app)
    await _put(app, headers)
    before = await _copy_page(app, headers)
    assert before["download_summary"]["total"] == 3
    await _owner(
        test_db_env,
        "UPDATE album_track SET upstream_missing_since = now() WHERE track_no = 2",
    )

    page = await _copy_page(app, headers)

    assert len(page["items"]) == 3
    assert page["download_summary"]["total"] == 2
    assert page["download_summary"]["available"] == 0


async def test_copia_sin_fetched_at_se_sirve_desde_el_proveedor(test_db_env: Settings) -> None:
    provider = _Provider({_album_id("a"): _three_positions(_album_id("a"))})
    app = _app(provider)
    _, headers = await _session(test_db_env, app)
    await _put(app, headers)
    await _owner(test_db_env, "UPDATE album_provider_ref SET fetched_at = NULL")
    calls_before = len(provider.calls)

    await _copy_page(app, headers)

    # Una llamada sirve la pagina en vivo y otra es el refresco en segundo plano (S5c); el
    # transporte ASGI espera a las tareas de fondo antes de devolver.
    assert len(provider.calls) == calls_before + 2
    (fetched_at,) = (await _owner(test_db_env, "SELECT fetched_at FROM album_provider_ref"))[0]
    assert fetched_at is not None


async def test_guardado_con_copia_es_por_usuario_y_cuenta_la_fila_heredada(
    test_db_env: Settings,
) -> None:
    provider = _Provider({_album_id("a"): _three_positions(_album_id("a"))})
    app = _app(provider)
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    user_c, headers_c = await _session(test_db_env, app)
    await _put(app, headers_a)
    await _seed_legacy(test_db_env, user_c, "a")

    page_a = await _copy_page(app, headers_a)
    page_b = await _copy_page(app, headers_b)
    page_c = await _copy_page(app, headers_c)

    assert page_a["user_state"]["is_saved"] is True
    assert page_b["user_state"] == {"is_saved": False, "saved_at": None}
    assert page_c["user_state"]["is_saved"] is True
    assert [r["video_id"] for r in page_b["items"]] == _VIDEO_IDS
    assert [r["video_id"] for r in page_a["items"]] == _VIDEO_IDS


async def test_guardar_se_ofrece_con_copia_sin_downloads_request_y_sin_copia_no(
    test_db_env: Settings,
) -> None:
    provider = _Provider({_album_id("a"): _three_positions(_album_id("a"))})
    app = _app(provider)
    _, headers_a = await _session(test_db_env, app)
    user_b, headers_b = await _session(test_db_env, app)
    await _revoke_downloads(test_db_env, user_b)

    without_copy = await _copy_page(app, headers_b)
    await _put(app, headers_a)
    with_copy = await _copy_page(app, headers_b)

    assert "save_album" not in without_copy["available_actions"]
    assert "save_album" in with_copy["available_actions"]


# --- 7. Descargar todo de un album externo con copia (S4c, T2e) ----------------

_BULKS = "/api/v1/me/bulk-downloads"


def _bulk_body(browse_id: str) -> dict:
    return {
        "source": {"kind": "external_album", "id": browse_id},
        "scope": "missing",
        "item_order": None,
        "acknowledge_deferral": True,
    }


async def _copy_track_ids(settings: Settings) -> list[uuid.UUID]:
    rows = await _owner(
        settings, "SELECT track_id FROM album_track ORDER BY disc_no, track_no"
    )
    return [row[0] for row in rows]


async def _bulk_items(settings: Settings) -> list:
    return await _owner(
        settings,
        "SELECT position, track_id, external_video_id, state, deferred_reason, failure_class "
        "FROM bulk_download_item ORDER BY position",
    )


async def _saved_copy(test_db_env: Settings):
    provider = _Provider({_album_id("a"): _three_positions(_album_id("a"))})
    app = _app(provider)
    user, headers = await _session(test_db_env, app)
    await _put(app, headers)
    assert provider.calls == [_album_id("a")]
    return provider, app, user, headers


async def test_t2e_bulk_con_copia_no_llama_al_proveedor_y_usa_las_pistas_de_la_copia(
    test_db_env: Settings,
) -> None:
    provider, app, _, headers = await _saved_copy(test_db_env)
    ids = await _copy_track_ids(test_db_env)
    assert len(ids) == 3

    response = await _call(app, "POST", _BULKS, headers, json=_bulk_body(_album_id("a")))

    assert response.status_code == 201, response.text
    assert provider.calls == [_album_id("a")]
    bulk = response.json()["bulk"]
    assert bulk["source"] == {"kind": "external_album", "id": _album_id("a")}
    assert (await _owner(test_db_env, "SELECT source_ref FROM bulk_download_request"))[0][0] == (
        "ytmusic:" + _album_id("a")
    )
    items = await _bulk_items(test_db_env)
    assert [row.track_id for row in items] == ids
    assert all(row.external_video_id is None for row in items)


async def test_t2e_el_omv_de_la_copia_no_se_rechaza_en_la_admision_queda_diferido_por_identidad(
    test_db_env: Settings,
) -> None:
    _, app, _, headers = await _saved_copy(test_db_env)

    response = await _call(app, "POST", _BULKS, headers, json=_bulk_body(_album_id("a")))

    assert response.status_code == 201, response.text
    items = await _bulk_items(test_db_env)
    states = [(row.state, row.deferred_reason, row.failure_class) for row in items]
    assert states == [("active", None, None), ("deferred", "identity", None), ("active", None, None)]


async def test_t2e_posicion_marcada_no_entra_en_el_lote(test_db_env: Settings) -> None:
    provider, app, _, headers = await _saved_copy(test_db_env)
    ids = await _copy_track_ids(test_db_env)
    await _owner(
        test_db_env, "UPDATE album_track SET upstream_missing_since = now() WHERE track_no = 2"
    )

    response = await _call(app, "POST", _BULKS, headers, json=_bulk_body(_album_id("a")))

    assert response.status_code == 201, response.text
    assert provider.calls == [_album_id("a")]
    items = await _bulk_items(test_db_env)
    assert [row.track_id for row in items] == [ids[0], ids[2]]


async def test_t2e_copia_sin_fetched_at_vuelve_al_proveedor_y_da_pistas_externas(
    test_db_env: Settings,
) -> None:
    provider, app, _, headers = await _saved_copy(test_db_env)
    await _owner(test_db_env, "UPDATE album_provider_ref SET fetched_at = NULL")

    response = await _call(app, "POST", _BULKS, headers, json=_bulk_body(_album_id("a")))

    assert response.status_code == 201, response.text
    assert provider.calls == [_album_id("a"), _album_id("a")]
    items = await _bulk_items(test_db_env)
    assert [row.external_video_id for row in items] == _VIDEO_IDS
    assert all(row.track_id is None for row in items)
    assert all(row.state == "deferred" for row in items)


async def test_t2e_previsualizacion_coincide_con_la_creacion(test_db_env: Settings) -> None:
    provider, app, _, headers = await _saved_copy(test_db_env)
    await _owner(
        test_db_env, "UPDATE album_track SET upstream_missing_since = now() WHERE track_no = 3"
    )

    preview = await _call(app, "POST", _BULKS + "/preview", headers, json=_bulk_body(_album_id("a")))
    assert preview.status_code == 200, preview.text
    assert provider.calls == [_album_id("a")]
    assert (await _owner(test_db_env, "SELECT count(*) FROM bulk_download_request"))[0][0] == 0

    created = await _call(app, "POST", _BULKS, headers, json=_bulk_body(_album_id("a")))
    assert created.status_code == 201, created.text
    body = preview.json()
    items = await _bulk_items(test_db_env)
    assert body["total"] == len(items) == created.json()["bulk"]["item_count"] == 2
    assert body["missing"] == 2
    assert body["external_missing"] == 0


async def test_t2e_todas_las_posiciones_marcadas_da_nothing_missing(
    test_db_env: Settings,
) -> None:
    provider, app, _, headers = await _saved_copy(test_db_env)
    await _owner(test_db_env, "UPDATE album_track SET upstream_missing_since = now()")

    response = await _call(app, "POST", _BULKS, headers, json=_bulk_body(_album_id("a")))

    assert response.status_code == 200, response.text
    assert response.json()["result"] == "nothing_missing"
    assert provider.calls == [_album_id("a")]
    assert (await _owner(test_db_env, "SELECT count(*) FROM bulk_download_request"))[0][0] == 0
