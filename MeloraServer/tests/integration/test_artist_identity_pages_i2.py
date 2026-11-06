"""Identidad de artista en las paginas (M10 v2 S2-S5) contra PostgreSQL real (`melora_ci`).

`GET /artists/{id}` (`youtube_music_browse_id`, `on_your_server`), `GET /search`
(fusion de artistas locales y externos) y `GET /external/artists/{browse_id}`
(`on_your_server`, `description`, `language`). Solo proveedor doble, sin red.
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.providers.catalog import ExternalArtistRef
from tests.integration.virtual_artwork_shape import assert_pending_virtual_artwork
from tests.integration.test_external_pages_route import (
    _artist_page as _page,
    _candidate,
    _client,
    _FakeProvider,
    _insert_artist,
    _insert_track,
    _migrated,  # noqa: F401  (fixture autouse)
    _owner_execute,
    _seed,
    _session,
)


@pytest.fixture(autouse=True)
async def _clean_musicbrainz_lookup(test_db_env: Settings, _migrated):
    # El TRUNCATE de la fixture de paginas no cubre esta tabla.
    await _owner_execute(test_db_env, "TRUNCATE musicbrainz_lookup")
    yield
    await _owner_execute(test_db_env, "TRUNCATE musicbrainz_lookup")


def _channel(letter: str) -> str:
    return "UC" + letter * 22


class _SearchProvider(_FakeProvider):
    def __init__(self, *, found: tuple[ExternalArtistRef, ...] = (), **kwargs) -> None:
        super().__init__(**kwargs)
        self._found = found

    async def search_artists(self, query: str, *, limit: int):
        self.calls.append("artists")
        return self._found


def _app(provider: object) -> object:
    return create_app(catalog_provider_factory=lambda: provider)


async def _get(app: object, headers: dict[str, str], path: str, **params: str) -> httpx.Response:
    async with _client(app) as client:
        return await client.get(path, headers=headers, params=params)


async def _ref(
    settings: Settings,
    artist_id: uuid.UUID,
    external_id: str,
    *,
    provider: str = "youtube_music",
    first_seen: str | None = None,
) -> None:
    columns = "artist_id, provider, external_id, confidence"
    values = f"'{artist_id}', '{provider}', '{external_id}', 'provider_declared'"
    if first_seen is not None:
        columns += ", first_seen_at"
        values += f", '{first_seen}'"
    await _owner_execute(
        settings, f"INSERT INTO artist_provider_ref ({columns}) VALUES ({values})"
    )


async def _artist_with_track(
    settings: Settings, name: str, title: str = "Cancion Uno", video_id: str | None = None
) -> tuple[uuid.UUID, uuid.UUID]:
    ids: list[uuid.UUID] = []

    async def fill(connection: AsyncConnection) -> None:
        artist = await _insert_artist(connection, name)
        ids.extend([artist, await _insert_track(connection, artist, title, video_id=video_id)])

    await _seed(settings, fill)
    return ids[0], ids[1]


# --- 1. GET /artists/{id} -----------------------------------------------------


async def test_detalle_sin_referencia_da_browse_id_null_y_on_your_server(
    test_db_env: Settings,
) -> None:
    artist, track = await _artist_with_track(test_db_env, "Grupo Prueba")
    app = _app(_FakeProvider())
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, f"/api/v1/artists/{artist}")).json()

    assert body["youtube_music_browse_id"] is None
    assert [row["track_id"] for row in body["on_your_server"]["tracks"]] == [str(track)]
    assert body["on_your_server"]["total_tracks"] == 1
    assert body["on_your_server"]["albums"] == []


async def test_detalle_con_referencia_da_el_canal(test_db_env: Settings) -> None:
    artist, _ = await _artist_with_track(test_db_env, "Grupo Prueba")
    await _ref(test_db_env, artist, _channel("a"))
    app = _app(_FakeProvider())
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, f"/api/v1/artists/{artist}")).json()

    assert body["youtube_music_browse_id"] == _channel("a")


async def test_con_dos_canales_gana_el_visto_antes(test_db_env: Settings) -> None:
    artist, _ = await _artist_with_track(test_db_env, "Grupo Prueba")
    await _ref(test_db_env, artist, _channel("a"), first_seen="2024-02-01T00:00:00Z")
    await _ref(test_db_env, artist, _channel("b"), first_seen="2024-01-01T00:00:00Z")
    app = _app(_FakeProvider())
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, f"/api/v1/artists/{artist}")).json()

    assert body["youtube_music_browse_id"] == _channel("b")


async def test_con_dos_canales_vistos_a_la_vez_gana_el_id_menor(test_db_env: Settings) -> None:
    artist, _ = await _artist_with_track(test_db_env, "Grupo Prueba")
    await _ref(test_db_env, artist, _channel("c"), first_seen="2024-01-01T00:00:00Z")
    await _ref(test_db_env, artist, _channel("b"), first_seen="2024-01-01T00:00:00Z")
    app = _app(_FakeProvider())
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, f"/api/v1/artists/{artist}")).json()

    assert body["youtube_music_browse_id"] == _channel("b")


async def _link_through_musicbrainz(settings: Settings, artist: uuid.UUID, channel: str) -> None:
    mbid = uuid.uuid4()
    await _ref(settings, artist, str(mbid), provider="musicbrainz")
    await _owner_execute(
        settings,
        "INSERT INTO musicbrainz_lookup (channel_id, status, mbid, checked_at) "
        f"VALUES ('{channel}', 'resolved', '{mbid}', now())",
    )


async def test_detalle_de_artista_solo_enlazado_por_musicbrainz_da_el_canal(
    test_db_env: Settings,
) -> None:
    artist, _ = await _artist_with_track(test_db_env, "Grupo Prueba")
    await _link_through_musicbrainz(test_db_env, artist, _channel("m"))
    app = _app(_FakeProvider())
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, f"/api/v1/artists/{artist}")).json()

    assert body["youtube_music_browse_id"] == _channel("m")


async def test_busqueda_de_artista_solo_enlazado_por_musicbrainz_sale_de_on_your_server(
    test_db_env: Settings,
) -> None:
    artist, _ = await _artist_with_track(test_db_env, "Zafiro Uno")
    await _link_through_musicbrainz(test_db_env, artist, _channel("m"))
    provider = _SearchProvider(found=(ExternalArtistRef(_channel("z"), "Zafiro Otro"),))
    app = _app(provider)
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, "/api/v1/search", q="zafiro", type="artists")).json()

    assert body["artists"]["on_your_server"] == []
    # M27: siempre presente; sin imagen del proveedor, null.
    # D-252: el artista del catálogo sin carátula sale con id virtual pendiente;
    # el externo sin imagen del proveedor sigue en null.
    linked, external = body["artists"]["not_on_your_server_yet"]
    assert_pending_virtual_artwork(linked.pop("artwork"))
    assert linked == {
        "browse_id": _channel("m"),
        "name": "Zafiro Uno",
        "catalog_artist_id": str(artist),
    }
    assert external == {"browse_id": _channel("z"), "name": "Zafiro Otro", "artwork": None}


async def test_on_your_server_respeta_los_topes_de_5_pistas_y_10_albumes(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        ids["artist"] = await _insert_artist(connection, "Grupo Prueba")
        for number in range(7):
            await _insert_track(connection, ids["artist"], f"Cancion {number}")
        for number in range(11):
            await connection.execute(
                text(
                    "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
                    "release_date, release_type, edition, total_tracks, normalizer_version, "
                    "created_at) VALUES (:id, :t, :t, :a, NULL, 'album', 'standard', NULL, 1, :now)"
                ),
                {
                    "id": uuid.uuid4(),
                    "t": f"album {number:02d}",
                    "a": ids["artist"],
                    "now": datetime.now(timezone.utc),
                },
            )

    await _seed(test_db_env, fill)
    app = _app(_FakeProvider())
    _, headers = await _session(test_db_env, app)

    shown = (await _get(app, headers, f"/api/v1/artists/{ids['artist']}")).json()["on_your_server"]

    assert len(shown["tracks"]) == 5
    assert shown["total_tracks"] == 7
    assert len(shown["albums"]) == 10


async def test_on_your_server_excluye_fundidas_y_pistas_ajenas_sin_audio(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}
    app = _app(_FakeProvider())
    _, mine = await _session(test_db_env, app)
    other_id, other = await _session(test_db_env, app)

    async def fill(connection: AsyncConnection) -> None:
        ids["artist"] = await _insert_artist(connection, "Grupo Prueba")
        ids["visible"] = await _insert_track(connection, ids["artist"], "Visible")
        ids["merged"] = await _insert_track(connection, ids["artist"], "Fundida")
        await connection.execute(
            text("UPDATE track SET merged_into_id = :v WHERE id = :m"),
            {"v": ids["visible"], "m": ids["merged"]},
        )
        ids["theirs"] = await _insert_track(
            connection, ids["artist"], "Ajena", state=None, requested_by=other_id
        )

    await _seed(test_db_env, fill)
    path = f"/api/v1/artists/{ids['artist']}"

    mine_shown = (await _get(app, mine, path)).json()["on_your_server"]
    other_shown = (await _get(app, other, path)).json()["on_your_server"]

    assert [row["track_id"] for row in mine_shown["tracks"]] == [str(ids["visible"])]
    assert mine_shown["total_tracks"] == 1
    assert {row["track_id"] for row in other_shown["tracks"]} == {
        str(ids["visible"]),
        str(ids["theirs"]),
    }
    assert other_shown["total_tracks"] == 2


async def test_artista_oculto_da_404_y_no_aporta_on_your_server_a_la_pagina_externa(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}
    app = _app(_FakeProvider(artist=_page()))
    me, headers = await _session(test_db_env, app)

    async def fill(connection: AsyncConnection) -> None:
        ids["artist"] = await _insert_artist(connection, "Grupo Oculto")
        await _insert_track(connection, ids["artist"], "Pendiente", state=None, requested_by=me)

    await _seed(test_db_env, fill)
    await _ref(test_db_env, ids["artist"], _channel("a"))

    detail = await _get(app, headers, f"/api/v1/artists/{ids['artist']}")
    external = (await _get(app, headers, f"/api/v1/external/artists/{_channel('a')}")).json()

    assert detail.status_code == 404
    assert external["on_your_server"] == {"tracks": [], "albums": [], "total_tracks": 0}


# --- 2. GET /search: fusion de artistas ----------------------------------------


async def test_busqueda_artista_con_canal_que_el_proveedor_devuelve_lleva_catalog_artist_id(
    test_db_env: Settings,
) -> None:
    artist, _ = await _artist_with_track(test_db_env, "Zafiro Uno")
    await _ref(test_db_env, artist, _channel("a"))
    provider = _SearchProvider(found=(ExternalArtistRef(_channel("a"), "Zafiro Uno"),))
    app = _app(provider)
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, "/api/v1/search", q="zafiro", type="artists")).json()

    assert body["artists"]["on_your_server"] == []
    # M27: siempre presente; sin imagen del proveedor, null.
    assert body["artists"]["not_on_your_server_yet"] == [
        {"browse_id": _channel("a"), "name": "Zafiro Uno", "artwork": None, "catalog_artist_id": str(artist)}
    ]


async def test_busqueda_artista_con_canal_que_el_proveedor_no_devuelve_va_primero(
    test_db_env: Settings,
) -> None:
    artist, _ = await _artist_with_track(test_db_env, "Zafiro Uno")
    await _ref(test_db_env, artist, _channel("a"))
    provider = _SearchProvider(found=(ExternalArtistRef(_channel("z"), "Zafiro Otro"),))
    app = _app(provider)
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, "/api/v1/search", q="zafiro", type="artists")).json()

    assert body["artists"]["on_your_server"] == []
    # M27: siempre presente; sin imagen del proveedor, null.
    # D-252: el artista del catálogo sin carátula sale con id virtual pendiente;
    # el externo sin imagen del proveedor sigue en null.
    linked, external = body["artists"]["not_on_your_server_yet"]
    assert_pending_virtual_artwork(linked.pop("artwork"))
    assert linked == {
        "browse_id": _channel("a"),
        "name": "Zafiro Uno",
        "catalog_artist_id": str(artist),
    }
    assert external == {"browse_id": _channel("z"), "name": "Zafiro Otro", "artwork": None}


async def test_busqueda_resuelta_por_musicbrainz_marca_al_externo_y_quita_al_local(
    test_db_env: Settings,
) -> None:
    artist, _ = await _artist_with_track(test_db_env, "Zafiro Uno")
    mbid = uuid.uuid4()
    await _ref(test_db_env, artist, str(mbid), provider="musicbrainz")
    await _owner_execute(
        test_db_env,
        "INSERT INTO musicbrainz_lookup (channel_id, status, mbid) "
        f"VALUES ('{_channel('m')}', 'resolved', '{mbid}')",
    )
    provider = _SearchProvider(found=(ExternalArtistRef(_channel("m"), "Zafiro 1"),))
    app = _app(provider)
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, "/api/v1/search", q="zafiro", type="artists")).json()

    assert body["artists"]["on_your_server"] == []
    # M27: siempre presente; sin imagen del proveedor, null.
    assert body["artists"]["not_on_your_server_yet"] == [
        {"browse_id": _channel("m"), "name": "Zafiro 1", "artwork": None, "catalog_artist_id": str(artist)}
    ]


async def test_busqueda_artista_local_sin_canal_se_queda_en_on_your_server(
    test_db_env: Settings,
) -> None:
    artist, _ = await _artist_with_track(test_db_env, "Zafiro Uno")
    provider = _SearchProvider(found=(ExternalArtistRef(_channel("z"), "Zafiro Otro"),))
    app = _app(provider)
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, "/api/v1/search", q="zafiro", type="artists")).json()

    assert [a["id"] for a in body["artists"]["on_your_server"]] == [str(artist)]
    # M27: siempre presente; sin imagen del proveedor, null.
    assert body["artists"]["not_on_your_server_yet"] == [
        {"browse_id": _channel("z"), "name": "Zafiro Otro", "artwork": None}
    ]


# --- 3. GET /external/artists/{browse_id} ---------------------------------------


async def test_pagina_externa_de_artista_mapeado_trae_on_your_server_con_video_id(
    test_db_env: Settings,
) -> None:
    artist, track = await _artist_with_track(
        test_db_env, "Grupo Prueba", "Cancion Zafiro", video_id="vidMapeado1"
    )
    await _ref(test_db_env, artist, _channel("a"))
    await _owner_execute(
        test_db_env,
        "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, "
        "release_type, edition, total_tracks, normalizer_version, created_at) "
        f"VALUES ('{uuid.uuid4()}', 'Disco', 'disco', '{artist}', NULL, 'album', 'standard', "
        "NULL, 1, now())",
    )
    app = _app(_FakeProvider(artist=_page(_candidate("vidExterno1"))))
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, f"/api/v1/external/artists/{_channel('a')}")).json()

    shown = body["on_your_server"]
    assert [(row["track_id"], row["video_id"]) for row in shown["tracks"]] == [
        (str(track), "vidMapeado1")
    ]
    assert [album["title"] for album in shown["albums"]] == ["Disco"]
    assert shown["total_tracks"] == 1
    assert body["artist"]["catalog_artist_id"] == str(artist)


async def test_pagina_externa_de_artista_trae_caratulas_en_on_your_server(
    test_db_env: Settings,
) -> None:
    """F16: pistas y álbumes de «On your server» llevan carátula, como en la página del catálogo."""
    ids: dict[str, uuid.UUID] = {}
    covered, bare = uuid.uuid4(), uuid.uuid4()

    async def fill(connection: AsyncConnection) -> None:
        ids["artist"] = await _insert_artist(connection, "Grupo Prueba")
        ids["with_art"] = await _insert_track(
            connection, ids["artist"], "Con caratula", video_id="vidConArte1"
        )
        ids["without_art"] = await _insert_track(
            connection, ids["artist"], "Sin caratula", video_id="vidSinArte1"
        )
        await connection.execute(
            text(
                "INSERT INTO artwork (id, kind, state, content_hash) "
                "VALUES (:id, 'cover', 'available', :h)"
            ),
            {"id": covered, "h": uuid.uuid4().hex * 2},
        )
        await connection.execute(
            text("UPDATE track SET artwork_id = :a WHERE id = :t"),
            {"a": covered, "t": ids["with_art"]},
        )
        for key, artwork_id in (("album_with", covered), ("album_without", None)):
            ids[key] = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
                    "release_date, release_type, edition, total_tracks, normalizer_version, "
                    "created_at, artwork_id) VALUES (:id, :t, :t, :a, NULL, 'album', "
                    "'standard', NULL, 1, :now, :art)"
                ),
                {
                    "id": ids[key],
                    "t": key,
                    "a": ids["artist"],
                    "now": datetime.now(timezone.utc),
                    "art": artwork_id,
                },
            )

    await _seed(test_db_env, fill)
    await _ref(test_db_env, ids["artist"], _channel("a"))
    app = _app(_FakeProvider(artist=_page(_candidate("vidExterno1"))))
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, f"/api/v1/external/artists/{_channel('a')}")).json()

    shown = body["on_your_server"]
    tracks = {row["track_id"]: row["track"]["artwork"] for row in shown["tracks"]}
    assert tracks[str(ids["with_art"])]["state"] == "available"
    assert tracks[str(ids["with_art"])]["artwork_id"] == str(covered)
    assert tracks[str(ids["with_art"])]["url"]
    assert_pending_virtual_artwork(tracks[str(ids["without_art"])])
    albums = {album["title"]: album["artwork"] for album in shown["albums"]}
    assert albums["album_with"]["state"] == "available"
    assert albums["album_with"]["url"]
    assert_pending_virtual_artwork(albums["album_without"])


async def test_pagina_externa_de_artista_sin_mapeo_trae_on_your_server_vacio_y_description(
    test_db_env: Settings,
) -> None:
    await _artist_with_track(test_db_env, "Grupo Prueba")
    page = dataclasses.replace(_page(), description="Una banda de prueba.")
    app = _app(_FakeProvider(artist=page))
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, f"/api/v1/external/artists/{_channel('a')}")).json()

    assert body["on_your_server"] == {"tracks": [], "albums": [], "total_tracks": 0}
    assert body["artist"]["description"] == "Una banda de prueba."
    assert body["artist"]["catalog_artist_id"] is None


async def test_language_mal_formado_da_422_sin_llamar_al_proveedor(test_db_env: Settings) -> None:
    provider = _FakeProvider(artist=_page())
    app = _app(provider)
    _, headers = await _session(test_db_env, app)
    path = f"/api/v1/external/artists/{_channel('a')}"

    for language in ("EN", "english", "es_ES", "es-es", "e"):
        response = await _get(app, headers, path, language=language)
        assert response.status_code == 422, language
    assert provider.calls == []

    ok = await _get(app, headers, path, language="es")
    assert ok.status_code == 200
