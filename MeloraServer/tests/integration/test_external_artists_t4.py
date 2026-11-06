"""Artistas externos seguidos (M10 T4; S15/S16/S25/S17) contra PostgreSQL real (`melora_ci`).

Pila real de `create_app` con un proveedor doble sin red que cuenta llamadas.
Siembra con el rol propietario; las peticiones van por HTTP con el rol de la app.
"""

from __future__ import annotations

import os
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_deletion import delete_user
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from tests.support.subject_digest import TEST_KEYRING
from melora.providers.catalog import ArtistPage
from melora.providers.errors import RateLimited, UpstreamUnavailable

_PASSWORD = "correcaminos-azul-42"
_EXTERNAL = "/api/v1/me/library/external-artists"
_CATALOG = "/api/v1/me/library/artists"
_SUMMARY = "/api/v1/me/library/summary"

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, "
    "followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, "
    "job_requester, acquisition_job, match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, track_artist, artist_provider_ref, "
    "musicbrainz_lookup, album_provider_ref, album_track, track, album, artist"
)


def _channel(letter: str) -> str:
    return "UC" + letter * 22


class _Provider:
    """Doble de proveedor: `get_artist` devuelve el nombre de `names` o falla con `error`."""

    def __init__(self, names: dict[str, str] | None = None, error: Exception | None = None):
        self._names = names or {}
        self._error = error
        self.calls: list[str] = []

    async def get_artist(self, browse_id: str, *, language: str = "en"):
        self.calls.append(browse_id)
        if self._error is not None:
            raise self._error
        name = self._names.get(browse_id, "Nombre Proveedor")
        return ArtistPage(
            browse_id=browse_id,
            name=name,
            monthly_listeners=None,
            top_tracks=(),
            albums=(),
            singles=(),
            related=(),
        )

    async def search_tracks(self, query, *, limit, kind=None):
        return ()

    async def search_artists(self, query, *, limit):
        return ()

    async def search_albums(self, query, *, limit):
        return ()

    async def get_album(self, browse_id):
        return None

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner(test_db_env, _TRUNCATE)
    await _owner(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    yield
    await _owner(test_db_env, _TRUNCATE)


async def _owner(settings: Settings, sql: str, params: dict | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(sql), params or {})
            return result.all() if result.returns_rows else None
    finally:
        await engine.dispose()


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


async def _session(settings: Settings, app: object):
    nombre = f"t4-{uuid.uuid4().hex[:12]}"
    user_id = await create_user(
        settings,
        NewUser(
            username=nombre, email=f"{nombre}@example.test", password=_PASSWORD, role=Role.LISTENER
        ),
        TEST_KEYRING,
    )
    async with _client(app) as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={"username": nombre, "password": _PASSWORD, "remember_device": False},
        )
    assert response.status_code == 200
    return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _call(app: object, method: str, path: str, headers: dict, **kwargs) -> httpx.Response:
    async with _client(app) as client:
        return await client.request(method, path, headers=headers, **kwargs)


async def _count_follows(settings: Settings) -> int:
    rows = await _owner(settings, "SELECT count(*) FROM followed_external_artist")
    return rows[0][0]


async def _seed_artist(settings: Settings, name: str = "Artista A") -> uuid.UUID:
    artist_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, "
        "created_at) VALUES (:id, :n, :n, NULL, 1, now())",
        {"id": artist_id, "n": name},
    )
    return artist_id


async def _ref(settings: Settings, artist_id: uuid.UUID, provider: str, external_id: str) -> None:
    await _owner(
        settings,
        "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
        "VALUES (:a, :p, :e, 'provider_declared')",
        {"a": artist_id, "p": provider, "e": external_id},
    )


async def _follow_catalog(settings: Settings, user_id: uuid.UUID, artist_id: uuid.UUID) -> None:
    await _owner(
        settings,
        "INSERT INTO followed_artist (user_id, artist_id) VALUES (:u, :a)",
        {"u": user_id, "a": artist_id},
    )


async def _catalog_follows(settings: Settings, user_id: uuid.UUID) -> int:
    rows = await _owner(
        settings, "SELECT count(*) FROM followed_artist WHERE user_id = :u", {"u": user_id}
    )
    return rows[0][0]


# --- 1. Seguir, dejar de seguir, listar, aislamiento -------------------------


async def test_seguir_nuevo_guarda_el_nombre_del_proveedor_y_repetir_no_vuelve_a_llamarlo(
    test_db_env: Settings,
) -> None:
    provider = _Provider({_channel("a"): "Nombre Del Proveedor"})
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    first = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a"),
                                                                "name": "Nombre Del Cliente"})
    second = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a")})
    listed = await _call(app, "GET", _EXTERNAL, headers)

    assert first.status_code == 200
    assert provider.calls == [_channel("a")]
    assert second.status_code == 200
    assert second.json()["followed_at"] == first.json()["followed_at"]
    items = listed.json()["items"]
    assert [item["artist"]["name"] for item in items] == ["Nombre Del Proveedor"]
    artwork = items[0]["artist"].pop("artwork")
    # M27 D-252: sin imagen del proveedor sale un `V` pendiente (v8) sin URL, no `null`.
    assert uuid.UUID(artwork["artwork_id"]).version == 8
    assert (artwork["state"], artwork["url"], artwork["expires_at"]) == ("pending", None, None)
    assert items[0]["artist"] == {
        "provider": "youtube_music",
        "browse_id": _channel("a"),
        "name": "Nombre Del Proveedor",
        "catalog_artist_id": None,
    }
    assert items[0]["followed_at"] == first.json()["followed_at"]


async def test_dejar_de_seguir_lo_quita_de_la_lista(test_db_env: Settings) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a")})

    deleted = await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": _channel("a")})
    listed = await _call(app, "GET", _EXTERNAL, headers)

    assert deleted.status_code == 204
    assert listed.json()["items"] == []


async def test_la_lista_pagina_con_cursor_sin_repetir_ni_perder(test_db_env: Settings) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    letters = ["a", "b", "c"]
    for letter in letters:
        put = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel(letter)})
        assert put.status_code == 200

    page_one = (await _call(app, "GET", _EXTERNAL, headers, params={"limit": 2})).json()
    assert len(page_one["items"]) == 2
    assert page_one["next_cursor"] is not None
    page_two = (
        await _call(
            app, "GET", _EXTERNAL, headers,
            params={"limit": 2, "cursor": page_one["next_cursor"]},
        )
    ).json()

    seen = [item["artist"]["browse_id"] for item in page_one["items"] + page_two["items"]]
    assert sorted(seen) == sorted(_channel(letter) for letter in letters)
    assert len(page_two["items"]) == 1
    assert page_two["next_cursor"] is None
    dates = [item["followed_at"] for item in page_one["items"] + page_two["items"]]
    assert dates == sorted(dates, reverse=True)


async def test_otro_usuario_no_ve_ni_comparte_lo_seguido(test_db_env: Settings) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    await _call(app, "PUT", _EXTERNAL, headers_a, params={"browse_id": _channel("a")})

    of_b = await _call(app, "GET", _EXTERNAL, headers_b)
    summary_b = await _call(app, "GET", _SUMMARY, headers_b)
    # B borrando el mismo canal no toca lo de A.
    await _call(app, "DELETE", _EXTERNAL, headers_b, params={"browse_id": _channel("a")})
    of_a = await _call(app, "GET", _EXTERNAL, headers_a)

    assert of_b.json()["items"] == []
    assert summary_b.json()["followed_external_artists"] == 0
    assert len(of_a.json()["items"]) == 1
    # B sigue el mismo canal: el proveedor se vuelve a consultar (no hay fila suya).
    again = await _call(app, "PUT", _EXTERNAL, headers_b, params={"browse_id": _channel("a")})
    assert again.status_code == 200
    assert provider.calls == [_channel("a"), _channel("a")]


async def test_borrar_al_usuario_borra_sus_seguidos_externos(test_db_env: Settings) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_a, headers_a = await _session(test_db_env, app)
    username_a = (await _owner(test_db_env, "SELECT username FROM app_user WHERE id = :u", {"u": user_a}))[0][0]
    _, headers_b = await _session(test_db_env, app)
    await _call(app, "PUT", _EXTERNAL, headers_a, params={"browse_id": _channel("a")})
    await _call(app, "PUT", _EXTERNAL, headers_b, params={"browse_id": _channel("a")})
    assert await _count_follows(test_db_env) == 2

    await delete_user(
        test_db_env, Keyring(active_version=1, keys_by_version={1: os.urandom(32)}), username_a
    )

    assert await _count_follows(test_db_env) == 1


# --- 2. Un fallo del proveedor no escribe nada -------------------------------


async def test_proveedor_limitado_da_429_con_retry_after_y_no_escribe(
    test_db_env: Settings,
) -> None:
    provider = _Provider(error=RateLimited("x"))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a")})

    assert response.status_code == 429
    assert response.json()["code"] == "external.rate_limited"
    assert int(response.headers["Retry-After"]) > 0
    assert await _count_follows(test_db_env) == 0


async def test_proveedor_caido_da_503_y_no_escribe(test_db_env: Settings) -> None:
    provider = _Provider(error=UpstreamUnavailable("x"))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a")})

    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert await _count_follows(test_db_env) == 0


async def test_nombre_vacio_del_proveedor_da_503_y_no_escribe(test_db_env: Settings) -> None:
    provider = _Provider({_channel("a"): "   "})
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a")})

    assert response.status_code == 503
    assert await _count_follows(test_db_env) == 0


@pytest.mark.parametrize("browse_id", ["UC" + "a" * 21, "MPREb_abc123XYZ", "UC" + "a" * 23])
async def test_browse_id_mal_formado_da_422_sin_llamar_al_proveedor(
    test_db_env: Settings, browse_id: str
) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    put = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": browse_id})
    delete = await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": browse_id})

    assert put.status_code == delete.status_code == 422
    assert provider.calls == []
    assert await _count_follows(test_db_env) == 0


async def test_put_con_cuerpo_da_413_sin_llamar_al_proveedor(test_db_env: Settings) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _call(
        app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a")}, content=b"{}"
    )

    assert response.status_code == 413
    assert provider.calls == []
    assert await _count_follows(test_db_env) == 0


# --- 3. Identidad ------------------------------------------------------------


async def test_canal_del_artista_que_ya_sigo_se_cuenta_una_vez_y_la_fila_trae_su_id(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_id, headers = await _session(test_db_env, app)
    artist_id = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist_id, "youtube_music", _channel("c"))
    await _follow_catalog(test_db_env, user_id, artist_id)
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("c")})

    summary = (await _call(app, "GET", _SUMMARY, headers)).json()
    listed = (await _call(app, "GET", _EXTERNAL, headers)).json()

    assert summary["followed_artists"] == 1
    assert summary["followed_external_artists"] == 0
    assert listed["items"][0]["artist"]["catalog_artist_id"] == str(artist_id)


async def test_dejar_de_seguir_el_canal_borra_tambien_el_seguimiento_del_catalogo(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_id, headers = await _session(test_db_env, app)
    artist_id = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist_id, "youtube_music", _channel("c"))
    await _ref(test_db_env, artist_id, "youtube_music", _channel("d"))
    await _follow_catalog(test_db_env, user_id, artist_id)
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("c")})
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("d")})

    deleted = await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": _channel("c")})

    assert deleted.status_code == 204
    assert await _catalog_follows(test_db_env, user_id) == 0
    assert await _count_follows(test_db_env) == 0


async def test_dejar_de_seguir_en_el_catalogo_borra_los_canales_externos(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_id, headers = await _session(test_db_env, app)
    artist_id = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist_id, "youtube_music", _channel("c"))
    await _follow_catalog(test_db_env, user_id, artist_id)
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("c")})

    deleted = await _call(app, "DELETE", _CATALOG, headers, params={"id": str(artist_id)})

    assert deleted.status_code == 204
    assert await _catalog_follows(test_db_env, user_id) == 0
    assert await _count_follows(test_db_env) == 0


async def test_canal_resuelto_por_musicbrainz_tambien_es_el_artista(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_id, headers = await _session(test_db_env, app)
    artist_id = await _seed_artist(test_db_env)
    mbid = uuid.uuid4()
    await _ref(test_db_env, artist_id, "musicbrainz", str(mbid))
    await _owner(
        test_db_env,
        "INSERT INTO musicbrainz_lookup (channel_id, status, mbid) VALUES (:c, 'resolved', :m)",
        {"c": _channel("d"), "m": mbid},
    )
    await _follow_catalog(test_db_env, user_id, artist_id)
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("d")})

    summary = (await _call(app, "GET", _SUMMARY, headers)).json()
    listed = (await _call(app, "GET", _EXTERNAL, headers)).json()

    assert summary["followed_artists"] == 1
    assert summary["followed_external_artists"] == 0
    assert listed["items"][0]["artist"]["catalog_artist_id"] == str(artist_id)


async def test_sin_identidad_confirmada_cada_relacion_vive_sola_y_se_cuenta(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_id, headers = await _session(test_db_env, app)
    artist_id = await _seed_artist(test_db_env)
    # Búsqueda de MusicBrainz sin resolver: no confirma nada.
    await _owner(
        test_db_env,
        "INSERT INTO musicbrainz_lookup (channel_id, status) VALUES (:c, 'pending')",
        {"c": _channel("e")},
    )
    await _follow_catalog(test_db_env, user_id, artist_id)
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("e")})
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("f")})

    summary = (await _call(app, "GET", _SUMMARY, headers)).json()
    listed = (await _call(app, "GET", _EXTERNAL, headers)).json()
    await _call(app, "DELETE", _EXTERNAL, headers, params={"browse_id": _channel("e")})

    assert summary["followed_artists"] == 1
    assert summary["followed_external_artists"] == 2
    assert all(item["artist"]["catalog_artist_id"] is None for item in listed["items"])
    assert await _catalog_follows(test_db_env, user_id) == 1


async def test_varios_canales_de_una_identidad_se_cuentan_una_vez(test_db_env: Settings) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    artist_id = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist_id, "youtube_music", _channel("c"))
    await _ref(test_db_env, artist_id, "youtube_music", _channel("d"))
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("c")})
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("d")})

    summary = (await _call(app, "GET", _SUMMARY, headers)).json()

    assert summary["followed_external_artists"] == 1
    assert summary["followed_artists"] == 0


# --- 4. Estado del usuario en la página externa del artista ------------------


def _page(channel: str) -> str:
    return f"/api/v1/external/artists/{channel}"


async def test_pagina_externa_seguido_externamente(test_db_env: Settings) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    put = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a")})

    page = (await _call(app, "GET", _page(_channel("a")), headers)).json()

    assert page["user_state"] == {"is_followed": True, "followed_at": put.json()["followed_at"]}
    assert "follow_artist" in page["available_actions"]


async def test_pagina_externa_seguido_solo_por_identidad_del_catalogo(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_id, headers = await _session(test_db_env, app)
    artist_id = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist_id, "youtube_music", _channel("c"))
    await _follow_catalog(test_db_env, user_id, artist_id)

    page = (await _call(app, "GET", _page(_channel("c")), headers)).json()

    assert page["user_state"]["is_followed"] is True
    assert page["user_state"]["followed_at"] is not None
    assert await _count_follows(test_db_env) == 0


async def test_pagina_externa_no_seguido(test_db_env: Settings) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    await _call(app, "PUT", _EXTERNAL, headers_a, params={"browse_id": _channel("a")})

    page = (await _call(app, "GET", _page(_channel("a")), headers_b)).json()

    assert page["user_state"] == {"is_followed": False, "followed_at": None}


async def test_pagina_externa_sin_permiso_no_anuncia_follow_artist(
    test_db_env: Settings,
) -> None:
    provider = _Provider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_id, headers = await _session(test_db_env, app)
    await _owner(
        test_db_env,
        "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
        "VALUES (:u, 'library.manage.own', false, now())",
        {"u": user_id},
    )

    page = (await _call(app, "GET", _page(_channel("a")), headers)).json()
    forbidden = await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a")})

    assert "follow_artist" not in page["available_actions"]
    assert forbidden.status_code == 403
    assert await _count_follows(test_db_env) == 0
