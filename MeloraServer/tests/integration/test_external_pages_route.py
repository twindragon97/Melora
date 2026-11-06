"""`GET /api/v1/external/albums|artists/{browse_id}` (M7 T10, `m7-search.md` §3.1.1).

Contra PostgreSQL real (`melora_ci`) y con un proveedor doble sin red que cuenta
llamadas. Siembra con el rol propietario; las peticiones van por HTTP con el rol
real de la aplicación.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import normalize_v1
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from melora.providers.catalog import (
    AlbumDetail,
    AlbumRef,
    ArtistPage,
    ArtistRef,
    CandidateTrack,
    ExternalArtistRef,
)
from melora.providers.errors import UpstreamChanged, UpstreamUnavailable

_LOGIN_PATH = "/api/v1/auth/login"
_SEARCH_PATH = "/api/v1/search"
_PASSWORD = "correcaminos-azul-42"
_ATV = "MUSIC_VIDEO_TYPE_ATV"
_OMV = "MUSIC_VIDEO_TYPE_OMV"
_UGC = "MUSIC_VIDEO_TYPE_UGC"
_RATE_LIMIT_ENV = "MELORA_EXTERNAL_SEARCH_RATE_LIMIT_PER_MINUTE"

_ALBUM_ID = "MPREb_abc123XYZ"
_ARTIST_ID = "UC" + "a" * 22

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)


# --- El proveedor doble -----------------------------------------------------


class _FakeProvider:
    def __init__(
        self,
        *,
        album: AlbumDetail | None = None,
        artist: ArtistPage | None = None,
        error: Exception | None = None,
    ) -> None:
        self._album = album
        self._artist = artist
        self._error = error
        self.calls: list[str] = []

    async def search_tracks(self, query: str, *, limit: int, kind=None):
        self.calls.append("tracks")
        return ()

    async def search_artists(self, query: str, *, limit: int):
        self.calls.append("artists")
        return ()

    async def search_albums(self, query: str, *, limit: int):
        self.calls.append("albums")
        return ()

    async def get_album(self, browse_id: str):
        self.calls.append("get_album")
        if self._error is not None:
            raise self._error
        return self._album

    async def get_artist(self, browse_id: str, *, language: str = "en"):
        self.calls.append("get_artist")
        if self._error is not None:
            raise self._error
        return self._artist

    async def aclose(self) -> None:
        return None


def _candidate(video_id: str, title: str = "Externa", video_type: str | None = _ATV):
    return CandidateTrack(
        video_id=video_id,
        title=title,
        artists=(ArtistRef("Grupo Externo"),),
        album_title="Disco Externo",
        duration_s=180,
        video_type=video_type,
    )


def _album(*tracks: CandidateTrack) -> AlbumDetail:
    return AlbumDetail(
        browse_id=_ALBUM_ID,
        title="Disco Externo",
        artists=(ArtistRef("Grupo Externo"),),
        year=2020,
        tracks=tracks,
    )


def _artist_page(*tracks: CandidateTrack, listeners: str | None = "36.7M") -> ArtistPage:
    return ArtistPage(
        browse_id=_ARTIST_ID,
        name="Grupo Externo",
        monthly_listeners=listeners,
        top_tracks=tracks,
        albums=(AlbumRef("MPREb_alb1", "Disco Uno", ("Grupo Externo",), 2019),),
        singles=(AlbumRef("MPREb_sin1", "Sencillo Uno", ("Grupo Externo",), None),),
        related=(ExternalArtistRef(browse_id="UC" + "b" * 22, name="Parecido"),),
    )


# --- Siembra ----------------------------------------------------------------


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


async def _owner_execute(settings: Settings, sql: str) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql))
    finally:
        await engine.dispose()


async def _seed(settings: Settings, fill) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await fill(connection)
    finally:
        await engine.dispose()


async def _counts(settings: Settings) -> dict[str, int]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result: dict[str, int] = {}
            for table in ("track", "artist", "track_recording", "audit_event"):
                row = await connection.execute(text(f"SELECT count(*) FROM {table}"))
                result[table] = row.scalar_one()
            return result
    finally:
        await engine.dispose()


async def _user(settings: Settings) -> tuple[uuid.UUID, NewUser]:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    nueva = NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=Role.LISTENER,
    )
    return await create_user(settings, nueva, TEST_KEYRING), nueva


async def _login(client: httpx.AsyncClient, account: NewUser) -> dict[str, str]:
    response = await client.post(
        _LOGIN_PATH,
        json={"username": account.username, "password": _PASSWORD, "remember_device": False},
    )
    assert response.status_code == 200, response.json().get("code")
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


async def _session(settings: Settings, app: object) -> tuple[uuid.UUID, dict[str, str]]:
    user_id, account = await _user(settings)
    async with _client(app) as client:
        return user_id, await _login(client, account)


async def _get(app: object, headers: dict[str, str], path: str) -> httpx.Response:
    async with _client(app) as client:
        return await client.get(path, headers=headers)


def _album_path(browse_id: str = _ALBUM_ID) -> str:
    return f"/api/v1/albums/ytm:{browse_id}"


def _artist_path(browse_id: str = _ARTIST_ID) -> str:
    return f"/api/v1/external/artists/{browse_id}"


async def _insert_artist(connection: AsyncConnection, name: str) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) VALUES (:id, :name, :n, NULL, 1, :now)"
        ),
        {
            "id": artist_id,
            "name": name,
            "n": normalize_v1(name),
            "now": datetime.now(timezone.utc),
        },
    )
    return artist_id


async def _insert_track(
    connection: AsyncConnection,
    artist_id: uuid.UUID,
    title: str,
    *,
    state: str | None = "available",
    video_id: str | None = None,
    requested_by: uuid.UUID | None = None,
) -> uuid.UUID:
    track_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, :title, :n, :a, 200000, NULL, 'original', 'explicit', '', "
            "NULL, true, :vk, 1, NULL, :now)"
        ),
        {
            "id": track_id,
            "title": title,
            "n": normalize_v1(title),
            "a": artist_id,
            "vk": uuid.uuid4().hex,
            "now": now,
        },
    )
    await connection.execute(
        text(
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:t, :a, 'primary', 0)"
        ),
        {"t": track_id, "a": artist_id},
    )
    if state is not None:
        asset_id = uuid.uuid4()
        await connection.execute(
            text(
                "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, "
                "container, codec, bitrate_bps, sample_rate_hz, channels, "
                "duration_ms_measured, source_kind, source_ref, acquired_at, "
                "acquired_by_source_id, state) "
                "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, "
                "200000, 'youtube_music', 'x', :now, NULL, :state)"
            ),
            {"id": asset_id, "sha": uuid.uuid4().hex, "now": now, "state": state},
        )
        await connection.execute(
            text(
                "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
                "VALUES (:t, :a, true, 'auto', :now)"
            ),
            {"t": track_id, "a": asset_id, "now": now},
        )
    if requested_by is not None:
        job_id = uuid.uuid4()
        await connection.execute(
            text(
                "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
                "VALUES (:id, :t, :vk, 'downloading')"
            ),
            {"id": job_id, "t": track_id, "vk": uuid.uuid4().hex},
        )
        await connection.execute(
            text(
                "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                "VALUES (:id, :j, :u, 'play_confirm', 'active')"
            ),
            {"id": uuid.uuid4(), "j": job_id, "u": requested_by},
        )
    if video_id is not None:
        await connection.execute(
            text(
                "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                "VALUES (:id, :t, :v, 'asserted')"
            ),
            {"id": uuid.uuid4(), "t": track_id, "v": video_id},
        )
    return track_id


# --- 1. browse_id inválido --------------------------------------------------

_INVALID_ALBUM_IDS = [
    pytest.param("MPREb_ab%20cd", id="espacio"),
    pytest.param("MPREb_ab.cd", id="punto"),
    pytest.param("MPREb_" + "a" * 33, id="demasiado-largo"),
    pytest.param("MPREb_", id="sin-cuerpo"),
    pytest.param("MPREb_abc%0A", id="salto-de-linea-final"),
    pytest.param("UC" + "a" * 22, id="prefijo-de-artista"),
]

_INVALID_ARTIST_IDS = [
    pytest.param("UC" + "a" * 21 + "%20", id="espacio"),
    pytest.param("UC" + "a" * 21 + ".", id="punto"),
    pytest.param("UC" + "a" * 23, id="demasiado-largo"),
    pytest.param("UC" + "a" * 21, id="demasiado-corto"),
    pytest.param("UC" + "a" * 22 + "%0A", id="salto-de-linea-final"),
    pytest.param("MPREb_abc123XYZ", id="prefijo-de-album"),
]


@pytest.mark.parametrize("browse_id", _INVALID_ALBUM_IDS)
async def test_album_con_browse_id_invalido_da_404_invalid_ref_sin_llamar_al_proveedor(
    test_db_env: Settings, browse_id: str
) -> None:
    provider = _FakeProvider(album=_album())
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _get(app, headers, _album_path(browse_id))

    assert response.status_code == 404
    assert response.json()["code"] == "album.invalid_ref"
    assert provider.calls == []


@pytest.mark.parametrize("browse_id", _INVALID_ARTIST_IDS)
async def test_artista_con_browse_id_invalido_da_422_sin_llamar_al_proveedor(
    test_db_env: Settings, browse_id: str
) -> None:
    provider = _FakeProvider(artist=_artist_page())
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _get(app, headers, _artist_path(browse_id))

    assert response.status_code == 422
    assert provider.calls == []


# --- 2. Mismo limitador que la búsqueda -------------------------------------


async def test_el_limite_de_la_busqueda_tambien_cierra_album_y_artista(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(_RATE_LIMIT_ENV, "2")
    provider = _FakeProvider(album=_album(_candidate("v1")), artist=_artist_page())
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)

    for _ in range(2):
        async with _client(app) as client:
            r = await client.get(_SEARCH_PATH, params={"q": "externa"}, headers=headers_a)
        assert r.json()["external"]["status"] == "ok"
    calls_after_search = len(provider.calls)

    album = await _get(app, headers_a, _album_path())
    artist = await _get(app, headers_a, _artist_path())

    assert album.status_code == 200
    assert album.json()["external"]["status"] == "rate_limited"
    assert album.json()["album"] is None
    assert artist.status_code == 200
    assert artist.json()["external"]["status"] == "rate_limited"
    assert artist.json()["artist"] is None
    assert len(provider.calls) == calls_after_search

    other = await _get(app, headers_b, _album_path())

    assert other.json()["external"]["status"] == "ok"
    assert len(provider.calls) == calls_after_search + 1


# --- 3. Proveedor caído o cambiado ------------------------------------------


@pytest.mark.parametrize("error", [UpstreamUnavailable("x"), UpstreamChanged("x")])
async def test_proveedor_caido_da_200_unavailable_con_cuerpo_vacio(
    test_db_env: Settings, error: Exception
) -> None:
    provider = _FakeProvider(error=error)
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    album = await _get(app, headers, _album_path())
    artist = await _get(app, headers, _artist_path())

    assert album.status_code == 200
    assert album.json()["album"] is None
    assert album.json()["items"] == []
    assert album.json()["external"] == {"status": "unavailable"}
    assert artist.status_code == 200
    assert artist.json() == {
        "artist": None,
        "top_tracks": [],
        "albums": [],
        "singles": [],
        "related": [],
        "external": {"status": "unavailable"},
    }


# --- 4. Pista del catálogo, una vez y en su posición ------------------------


async def test_pista_disponible_sale_como_fila_del_catalogo_una_vez_y_en_su_posicion(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        ids["local"] = await _insert_track(
            connection, artista, "Cancion Zafiro", video_id="vid-local"
        )

    await _seed(test_db_env, fill)
    tracks = (
        _candidate("vid-ext-1"),
        _candidate("vid-local", "Cancion Zafiro"),
        _candidate("vid-local", "Cancion Zafiro"),
        _candidate("vid-ext-2"),
    )
    provider = _FakeProvider(album=_album(*tracks), artist=_artist_page(*tracks))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    album_rows = (await _get(app, headers, _album_path())).json()["items"]
    artist_rows = (await _get(app, headers, _artist_path())).json()["top_tracks"]

    for rows in (album_rows, artist_rows):
        assert len(rows) == 3
        assert rows[0]["video_id"] == "vid-ext-1"
        assert rows[1]["track_id"] == str(ids["local"])
        assert rows[2]["video_id"] == "vid-ext-2"


# --- 5. Pista ajena sin audio -----------------------------------------------


async def test_pista_ajena_con_recording_y_sin_audio_sale_externa_sin_track_id(
    test_db_env: Settings,
) -> None:
    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        await _insert_track(
            connection, artista, "Cancion Turquesa", state=None, video_id="vid-ajena"
        )

    await _seed(test_db_env, fill)
    track = _candidate("vid-ajena", "Cancion Turquesa")
    provider = _FakeProvider(album=_album(track), artist=_artist_page(track))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    album_rows = (await _get(app, headers, _album_path())).json()["items"]
    artist_rows = (await _get(app, headers, _artist_path())).json()["top_tracks"]

    for rows in (album_rows, artist_rows):
        assert [row["video_id"] for row in rows] == ["vid-ajena"]
        assert "track_id" not in rows[0]


# --- 6. videoType -----------------------------------------------------------


async def test_un_video_type_no_permitido_o_ausente_no_sale(test_db_env: Settings) -> None:
    tracks = (
        _candidate("vid-atv", video_type=_ATV),
        _candidate("vid-omv", video_type=_OMV),
        _candidate("vid-ugc", video_type=_UGC),
        _candidate("vid-none", video_type=None),
    )
    provider = _FakeProvider(album=_album(*tracks), artist=_artist_page(*tracks))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    album_rows = (await _get(app, headers, _album_path())).json()["items"]
    artist_rows = (await _get(app, headers, _artist_path())).json()["top_tracks"]

    for rows in (album_rows, artist_rows):
        assert [row["video_id"] for row in rows] == ["vid-atv", "vid-omv"]


# --- 7. Aislamiento ---------------------------------------------------------


async def test_pista_descargando_sale_del_catalogo_solo_para_su_solicitante(
    test_db_env: Settings,
) -> None:
    provider = _FakeProvider(
        album=_album(_candidate("vid-desc", "Cancion Escarlata")),
        artist=_artist_page(_candidate("vid-desc", "Cancion Escarlata")),
    )
    app = create_app(catalog_provider_factory=lambda: provider)
    user_a, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        ids["pista"] = await _insert_track(
            connection,
            artista,
            "Cancion Escarlata",
            state="downloading",
            requested_by=user_a,
            video_id="vid-desc",
        )

    await _seed(test_db_env, fill)

    for path, key in ((_album_path(), "items"), (_artist_path(), "top_tracks")):
        rows_a = (await _get(app, headers_a, path)).json()[key]
        rows_b = (await _get(app, headers_b, path)).json()[key]

        assert [row.get("track_id") for row in rows_a] == [str(ids["pista"])]
        assert [row["video_id"] for row in rows_b] == ["vid-desc"]
        assert "track_id" not in rows_b[0]


# --- 8. Solo lectura --------------------------------------------------------


async def test_abrir_las_paginas_no_escribe_en_catalogo_ni_auditoria(
    test_db_env: Settings,
) -> None:
    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        await _insert_track(connection, artista, "Cancion Zafiro", video_id="vid-local")

    await _seed(test_db_env, fill)
    tracks = (_candidate("vid-local", "Cancion Zafiro"), _candidate("vid-ext"))
    provider = _FakeProvider(album=_album(*tracks), artist=_artist_page(*tracks))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    before = await _counts(test_db_env)

    for _ in range(3):
        assert (await _get(app, headers, _album_path())).status_code == 200
        assert (await _get(app, headers, _artist_path())).status_code == 200

    assert await _counts(test_db_env) == before


# --- 9. Forma del artista ---------------------------------------------------


@pytest.mark.parametrize("listeners", ["36.7M", None])
async def test_artista_devuelve_albums_singles_y_related_con_la_forma_del_contrato(
    test_db_env: Settings, listeners: str | None
) -> None:
    provider = _FakeProvider(artist=_artist_page(listeners=listeners))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, _artist_path())).json()

    assert body["external"] == {"status": "ok"}
    assert body["artist"] == {
        "browse_id": _ARTIST_ID,
        "name": "Grupo Externo",
        "monthly_listeners": listeners,
        "description": None,
        # M23c E2: el canal del proveedor falso no está mapeado a ningún artista del catálogo.
        "catalog_artist_id": None,
        "artwork": None,  # M27: siempre presente; sin imagen del proveedor, null.
    }
    assert body["top_tracks"] == []
    assert body["albums"] == [
        {
            "browse_id": "MPREb_alb1",
            "title": "Disco Uno",
            "artists": ["Grupo Externo"],
            "year": 2019,
            "artwork": None,  # M27: siempre presente; sin imagen del proveedor, null.
        }
    ]
    assert body["singles"] == [
        {
            "browse_id": "MPREb_sin1",
            "title": "Sencillo Uno",
            "artists": ["Grupo Externo"],
            "year": None,
            "artwork": None,  # M27: siempre presente; sin imagen del proveedor, null.
        }
    ]
    assert body["related"] == [
        # M27: siempre presente; sin imagen del proveedor, null.
        {"browse_id": "UC" + "b" * 22, "name": "Parecido", "artwork": None}
    ]


async def test_album_devuelve_su_cabecera(test_db_env: Settings) -> None:
    provider = _FakeProvider(album=_album(_candidate("v1")))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    body = (await _get(app, headers, _album_path())).json()

    assert body["source"] == "youtube_music"
    assert body["album"]["canonical_ref"] == f"ytm:{_ALBUM_ID}"
    assert body["album"]["browse_id"] == _ALBUM_ID
    assert body["album"]["title"] == "Disco Externo"
    assert body["album"]["artists"] == [{"id": None, "browse_id": None, "name": "Grupo Externo"}]
    assert body["album"]["year"] == 2020
    assert body["album"]["artwork"] is None  # M27: siempre presente; sin imagen, null.
    assert body["external"]["status"] == "ok"


# --- 10. Sin sesión ---------------------------------------------------------


async def test_sin_sesion_da_401_sin_llamar_al_proveedor(test_db_env: Settings) -> None:
    provider = _FakeProvider(album=_album(), artist=_artist_page())
    app = create_app(catalog_provider_factory=lambda: provider)

    album = await _get(app, {}, _album_path())
    artist = await _get(app, {}, _artist_path())

    assert (album.status_code, artist.status_code) == (401, 401)
    assert provider.calls == []


# --- user_state: del solicitante, no de otro; las externas no lo llevan -----


async def test_la_fila_local_trae_el_like_del_solicitante_y_la_externa_no_trae_estado(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        ids["local"] = await _insert_track(
            connection, artista, "Cancion Zafiro", video_id="vid-local"
        )

    await _seed(test_db_env, fill)
    tracks = (_candidate("vid-ext-1"), _candidate("vid-local", "Cancion Zafiro"))
    provider = _FakeProvider(album=_album(*tracks), artist=_artist_page(*tracks))
    app = create_app(catalog_provider_factory=lambda: provider)
    liker_id, liker_headers = await _session(test_db_env, app)
    _, stranger_headers = await _session(test_db_env, app)
    await _owner_execute(
        test_db_env,
        f"INSERT INTO track_like (user_id, track_id) VALUES ('{liker_id}', '{ids['local']}')",
    )

    for path, key in ((_album_path(), "items"), (_artist_path(), "top_tracks")):
        mine = (await _get(app, liker_headers, path)).json()[key]
        theirs = (await _get(app, stranger_headers, path)).json()[key]
        assert mine[1]["user_state"]["is_liked"] is True
        assert mine[1]["user_state"]["added_at"].endswith("Z")
        assert theirs[1]["user_state"] == {"is_liked": False, "in_library": False, "added_at": None}
        assert "user_state" not in mine[0]


# --- S1b: `video_id` en las filas del catálogo -------------------------------


async def test_la_fila_del_catalogo_lleva_el_video_id_que_la_pagina_encontro(
    test_db_env: Settings,
) -> None:
    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        await _insert_track(connection, artista, "Cancion Zafiro", video_id="vid-local")

    await _seed(test_db_env, fill)
    track = _candidate("vid-local", "Cancion Zafiro")
    provider = _FakeProvider(album=_album(track), artist=_artist_page(track))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    album_row = (await _get(app, headers, _album_path())).json()["items"][0]
    artist_row = (await _get(app, headers, _artist_path())).json()["top_tracks"][0]

    assert album_row["video_id"] == "vid-local"
    assert artist_row["video_id"] == "vid-local"


async def test_on_your_server_lee_el_video_id_confirmado_y_null_si_no_hay_mapeo(
    test_db_env: Settings,
) -> None:
    from melora.interfaces.http.artist_on_server import load_artist_on_server

    ids: dict[str, uuid.UUID] = {}
    seen: dict[str, object] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        ids["artist"] = artista
        ids["mapped"] = await _insert_track(connection, artista, "Con Mapeo", video_id="vid-map")
        ids["bare"] = await _insert_track(connection, artista, "Sin Mapeo")
        found = await load_artist_on_server(
            connection, user_id=uuid.uuid4(), artist_ids=[artista]
        )
        seen["found"] = found

    await _seed(test_db_env, fill)
    found = seen["found"]
    assert set(found.track_ids) == {ids["mapped"], ids["bare"]}  # type: ignore[attr-defined]
    assert found.video_ids == {ids["mapped"]: "vid-map"}  # type: ignore[attr-defined]
