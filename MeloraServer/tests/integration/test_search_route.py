"""`GET /api/v1/search` (M7 T2, `m7-search.md` §3.1) contra PostgreSQL real.

El proveedor es un doble sin red que cuenta llamadas por método. Se siembra con
el rol propietario y se busca por HTTP con el rol real de la aplicación.

La búsqueda **local** sale del texto de la consulta, no del proveedor: para que
una pista local aparezca, su título tiene que casar con `q`. El proveedor solo
decide qué `video_id` se pintan como externos y cuáles ya son locales (D-149).
"""

from __future__ import annotations

import logging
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
from melora.providers.catalog import AlbumRef, ArtistRef, CandidateTrack, ExternalArtistRef
from melora.providers.errors import RateLimited, UpstreamChanged, UpstreamUnavailable

_LOGIN_PATH = "/api/v1/auth/login"
_SEARCH_PATH = "/api/v1/search"
_PASSWORD = "correcaminos-azul-42"
_ATV = "MUSIC_VIDEO_TYPE_ATV"
_OMV = "MUSIC_VIDEO_TYPE_OMV"
_UGC = "MUSIC_VIDEO_TYPE_UGC"
_RATE_LIMIT_ENV = "MELORA_EXTERNAL_SEARCH_RATE_LIMIT_PER_MINUTE"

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
        tracks: tuple[CandidateTrack, ...] = (),
        artists: tuple[ExternalArtistRef, ...] = (),
        albums: tuple[AlbumRef, ...] = (),
        error: Exception | None = None,
    ) -> None:
        self._tracks = tracks
        self._artists = artists
        self._albums = albums
        self._error = error
        self.calls: list[str] = []

    async def search_tracks(self, query: str, *, limit: int, kind=None):
        self.calls.append("tracks")
        if self._error is not None:
            raise self._error
        return self._tracks

    async def search_artists(self, query: str, *, limit: int):
        self.calls.append("artists")
        return self._artists

    async def search_albums(self, query: str, *, limit: int):
        self.calls.append("albums")
        return self._albums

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


async def _artist(connection: AsyncConnection, name: str) -> uuid.UUID:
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


async def _track(
    connection: AsyncConnection,
    artist_id: uuid.UUID,
    title: str,
    *,
    state: str | None = "available",
    video_id: str | None = None,
    requested_by: uuid.UUID | None = None,
    album_title: str | None = None,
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
    if album_title is not None:
        album_id = uuid.uuid4()
        await connection.execute(
            text(
                "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
                "release_date, release_type, edition, total_tracks, normalizer_version, "
                "created_at) VALUES (:id, :t, :n, :a, NULL, 'album', 'standard', NULL, 1, :now)"
            ),
            {
                "id": album_id,
                "t": album_title,
                "n": normalize_v1(album_title),
                "a": artist_id,
                "now": now,
            },
        )
        await connection.execute(
            text(
                "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                "VALUES (:al, :t, 1, 1)"
            ),
            {"al": album_id, "t": track_id},
        )
    return track_id


async def _search(
    app: object, headers: dict[str, str], q: str, **params: str
) -> httpx.Response:
    async with _client(app) as client:
        return await client.get(_SEARCH_PATH, params={"q": q, **params}, headers=headers)


async def _session(settings: Settings, app: object) -> tuple[uuid.UUID, dict[str, str]]:
    user_id, account = await _user(settings)
    async with _client(app) as client:
        return user_id, await _login(client, account)


def _local_ids(body: dict) -> list[str]:
    return [row["track_id"] for row in body["tracks"]["on_your_server"]]


def _external_video_ids(body: dict) -> list[str]:
    return [row["video_id"] for row in body["tracks"]["not_on_your_server_yet"]]


# --- 1. D-149 ---------------------------------------------------------------


async def test_la_misma_video_id_de_una_pista_disponible_sale_solo_en_local(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        ids["local"] = await _track(
            connection, artista, "Cancion Zafiro", video_id="vid-local-1"
        )

    await _seed(test_db_env, fill)
    provider = _FakeProvider(
        tracks=(_candidate("vid-local-1", "Cancion Zafiro"), _candidate("vid-ext-1"))
    )
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _search(app, headers, "zafiro")

    assert response.status_code == 200
    body = response.json()
    assert body["external"]["status"] == "ok"
    assert _local_ids(body) == [str(ids["local"])]
    assert _external_video_ids(body) == ["vid-ext-1"]


# --- 2. D-150 ---------------------------------------------------------------


async def test_pista_ajena_con_recording_y_sin_audio_sale_externa_sin_track_id(
    test_db_env: Settings,
) -> None:
    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        await _track(
            connection, artista, "Cancion Turquesa", state=None, video_id="vid-ajena"
        )

    await _seed(test_db_env, fill)
    provider = _FakeProvider(tracks=(_candidate("vid-ajena", "Cancion Turquesa"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    body = (await _search(app, headers, "turquesa")).json()

    assert body["tracks"]["on_your_server"] == []
    externas = body["tracks"]["not_on_your_server_yet"]
    assert [row["video_id"] for row in externas] == ["vid-ajena"]
    assert "track_id" not in externas[0]


# --- 3. videoType -----------------------------------------------------------


async def test_un_video_type_no_permitido_o_ausente_no_sale(test_db_env: Settings) -> None:
    provider = _FakeProvider(
        tracks=(
            _candidate("vid-atv", video_type=_ATV),
            _candidate("vid-omv", video_type=_OMV),
            _candidate("vid-ugc", video_type=_UGC),
            _candidate("vid-none", video_type=None),
        )
    )
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    body = (await _search(app, headers, "externa")).json()

    assert _external_video_ids(body) == ["vid-atv", "vid-omv"]


# --- 4. Degradación ---------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (UpstreamChanged("x"), "unavailable"),
        (UpstreamUnavailable("x"), "unavailable"),
        (RateLimited("x"), "rate_limited"),
    ],
)
async def test_un_fallo_del_proveedor_da_200_con_lo_local_y_bloques_externos_vacios(
    test_db_env: Settings, error: Exception, status: str
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        ids["local"] = await _track(connection, artista, "Cancion Ambar")

    await _seed(test_db_env, fill)
    provider = _FakeProvider(
        error=error,
        artists=(ExternalArtistRef(browse_id="UC1", name="Ambar Externo"),),
        albums=(AlbumRef(browse_id="MPRE1", title="Ambar Disco"),),
    )
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _search(app, headers, "ambar")

    assert response.status_code == 200
    body = response.json()
    assert body["external"]["status"] == status
    assert _local_ids(body) == [str(ids["local"])]
    for kind in ("tracks", "artists", "albums"):
        assert body[kind]["not_on_your_server_yet"] == []


# --- 5. Ritmo ---------------------------------------------------------------


async def test_el_limite_por_usuario_no_llama_al_proveedor_y_no_afecta_a_otro(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(_RATE_LIMIT_ENV, "2")
    provider = _FakeProvider(tracks=(_candidate("vid-1"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)

    statuses = [
        (await _search(app, headers_a, "externa", type="songs")).json()["external"]["status"]
        for _ in range(3)
    ]

    assert statuses == ["ok", "ok", "rate_limited"]
    assert len(provider.calls) == 2

    body_b = (await _search(app, headers_b, "externa", type="songs")).json()

    assert body_b["external"]["status"] == "ok"
    assert len(provider.calls) == 3


# --- 6. Aislamiento de «On your server» -------------------------------------


async def test_una_pista_descargando_con_solicitud_viva_sale_solo_para_su_solicitante(
    test_db_env: Settings,
) -> None:
    provider = _FakeProvider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_a, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        ids["pista"] = await _track(
            connection, artista, "Cancion Escarlata", state="downloading", requested_by=user_a
        )

    await _seed(test_db_env, fill)

    body_a = (await _search(app, headers_a, "escarlata")).json()
    body_b = (await _search(app, headers_b, "escarlata")).json()

    assert _local_ids(body_a) == [str(ids["pista"])]
    assert _local_ids(body_b) == []


# --- 7. Los cuatro type -----------------------------------------------------


@pytest.mark.parametrize(
    ("search_type", "expected_calls", "filled"),
    [
        ("all", {"tracks", "artists", "albums"}, {"tracks", "artists", "albums"}),
        ("songs", {"tracks"}, {"tracks"}),
        ("artists", {"artists"}, {"artists"}),
        ("albums", {"albums"}, {"albums"}),
    ],
)
async def test_el_type_solo_consulta_y_devuelve_el_bloque_pedido(
    test_db_env: Settings, search_type: str, expected_calls: set[str], filled: set[str]
) -> None:
    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Quimera Cantante")
        await _track(connection, artista, "Quimera Cancion")
        await _track(connection, artista, "Otra Quimera", album_title="Quimera Disco")

    await _seed(test_db_env, fill)
    provider = _FakeProvider(
        tracks=(_candidate("vid-q", "Quimera"),),
        artists=(ExternalArtistRef(browse_id="UCq", name="Quimera Externa"),),
        albums=(AlbumRef(browse_id="MPREq", title="Quimera Externo"),),
    )
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    body = (await _search(app, headers, "quimera", type=search_type)).json()

    assert body["type"] == search_type
    assert set(provider.calls) == expected_calls
    for kind in ("tracks", "artists", "albums"):
        for block in ("on_your_server", "not_on_your_server_yet"):
            assert bool(body[kind][block]) == (kind in filled), (kind, block)


# --- 8. D-157 ---------------------------------------------------------------


async def test_un_artista_local_y_uno_externo_con_el_mismo_nombre_salen_los_dos(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        ids["artista"] = await _artist(connection, "AC/DC")
        await _track(connection, ids["artista"], "Thunderstruck")

    await _seed(test_db_env, fill)
    provider = _FakeProvider(artists=(ExternalArtistRef(browse_id="UCacdc", name="AC/DC"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    body = (await _search(app, headers, "AC/DC", type="artists")).json()

    assert [a["id"] for a in body["artists"]["on_your_server"]] == [str(ids["artista"])]
    assert [a["browse_id"] for a in body["artists"]["not_on_your_server_yet"]] == ["UCacdc"]


# --- 9. top_result, q, sesión -----------------------------------------------


async def test_top_result_es_null_siempre(test_db_env: Settings) -> None:
    provider = _FakeProvider(tracks=(_candidate("vid-1"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    for search_type in ("all", "songs", "artists", "albums"):
        body = (await _search(app, headers, "externa", type=search_type)).json()
        assert body["top_result"] is None, search_type


@pytest.mark.parametrize("q", ["", "   ", "x" * 201])
async def test_q_fuera_de_rango_da_422_sin_llamar_al_proveedor(
    test_db_env: Settings, q: str
) -> None:
    provider = _FakeProvider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _search(app, headers, q)

    assert response.status_code == 422
    assert provider.calls == []


async def test_q_de_200_caracteres_es_valida(test_db_env: Settings) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    _, headers = await _session(test_db_env, app)

    assert (await _search(app, headers, "x" * 200)).status_code == 200


async def test_sin_sesion_da_401(test_db_env: Settings) -> None:
    provider = _FakeProvider()
    app = create_app(catalog_provider_factory=lambda: provider)

    response = await _search(app, {}, "algo")

    assert response.status_code == 401
    assert provider.calls == []


# --- 10. Pista sin álbum ----------------------------------------------------


async def test_una_pista_sin_album_sale_en_local_con_album_null(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        ids["pista"] = await _track(connection, artista, "Cancion Huerfana")

    await _seed(test_db_env, fill)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    _, headers = await _session(test_db_env, app)

    body = (await _search(app, headers, "huerfana")).json()

    rows = body["tracks"]["on_your_server"]
    assert [row["track_id"] for row in rows] == [str(ids["pista"])]
    assert rows[0]["track"]["album"] is None


# --- 11. q fuera de los logs ------------------------------------------------


async def test_la_consulta_no_aparece_en_los_registros(
    test_db_env: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Captura los registros de la aplicación. La línea de acceso de Uvicorn **no**
    se ve: `ASGITransport` no pasa por el servidor, así que esa parte no está probada."""
    secreto = "zorzal-secreto-9137"
    # Todo UGC: el filtro descarta todo y `external_search` escribe su aviso, que
    # es el único registro del servidor en este camino y hace de control.
    provider = _FakeProvider(tracks=(_candidate("vid-1", video_type=_UGC),))
    failing = _FakeProvider(error=UpstreamChanged(secreto))
    app_ok = create_app(catalog_provider_factory=lambda: provider)
    app_fail = create_app(catalog_provider_factory=lambda: failing)
    _, headers_ok = await _session(test_db_env, app_ok)
    _, headers_fail = await _session(test_db_env, app_fail)

    with caplog.at_level(logging.DEBUG):
        caplog.clear()
        ok = await _search(app_ok, headers_ok, secreto)
        invalid = await _search(app_ok, headers_ok, secreto + "x" * 200)
        failed = await _search(app_fail, headers_fail, secreto)

    assert (ok.status_code, invalid.status_code, failed.status_code) == (200, 422, 200)
    # `httpx` y `httpcore` registran la URL del lado del **cliente de prueba**,
    # que no existe en producción: no son registros del servidor.
    server_records = [
        r for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))
    ]
    assert server_records  # el control: se está capturando algo del servidor
    assert all(secreto not in r.getMessage() for r in server_records)


# --- 6. Revisión (a) M1: la pista propia que solo da el proveedor -----------


async def test_pista_propia_que_el_proveedor_da_y_la_local_dejo_fuera_sale_al_final_una_vez(
    test_db_env: Settings,
) -> None:
    video_by_track: dict[str, str] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        for n in range(11):
            video_id = f"vid-empate-{n:02d}"
            track_id = await _track(connection, artista, "Cancion Zafiro", video_id=video_id)
            video_by_track[str(track_id)] = video_id

    await _seed(test_db_env, fill)
    sin_proveedor = create_app(catalog_provider_factory=lambda: _FakeProvider())
    _, headers = await _session(test_db_env, sin_proveedor)
    solo_local = _local_ids((await _search(sin_proveedor, headers, "zafiro")).json())
    assert len(solo_local) == 10
    (dejada_fuera,) = set(video_by_track) - set(solo_local)

    # El proveedor da la que la local dejó fuera y una que ya estaba entre las locales.
    provider = _FakeProvider(
        tracks=(
            _candidate(video_by_track[dejada_fuera], "Cancion Zafiro"),
            _candidate(video_by_track[solo_local[0]], "Cancion Zafiro"),
        )
    )
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    body = (await _search(app, headers, "zafiro")).json()

    ids = _local_ids(body)
    assert ids == [*solo_local, dejada_fuera]
    assert ids.count(dejada_fuera) == 1
    assert _external_video_ids(body) == []


# --- 7. Revisión (b) 1: misma disponibilidad que en la biblioteca -----------


async def test_pista_propia_con_intento_fallido_previo_tiene_la_disponibilidad_de_la_biblioteca(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    user_id, headers = await _session(test_db_env, app)

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        ids["track"] = await _track(
            connection,
            artista,
            "Cancion Turquesa",
            state=None,
            requested_by=user_id,
            album_title="Disco Turquesa",
        )
        failed_job = uuid.uuid4()
        await connection.execute(
            text(
                "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
                "VALUES (:id, :t, :vk, 'failed')"
            ),
            {"id": failed_job, "t": ids["track"], "vk": uuid.uuid4().hex},
        )
        await connection.execute(
            text(
                "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                "VALUES (:id, :j, :u, 'play_confirm', 'active')"
            ),
            {"id": uuid.uuid4(), "j": failed_job, "u": user_id},
        )
        ids["album"] = (
            await connection.execute(text("SELECT album_id FROM album_track"))
        ).scalar_one()

    await _seed(test_db_env, fill)

    body = (await _search(app, headers, "turquesa")).json()
    async with _client(app) as client:
        album = await client.get(f"/api/v1/albums/{ids['album']}", headers=headers)

    search_row = body["tracks"]["on_your_server"][0]
    assert search_row["availability"] == album.json()["items"][0]["availability"]


@pytest.mark.parametrize("q", ["a\x00b", "a\x1bb", "a\nb", "ﷺ" * 200, "ﬃ" * 100 + "ﷻ" * 100])
async def test_q_con_control_o_clave_que_crece_con_nfkc_da_422_y_no_llega_a_la_base(
    test_db_env: Settings, q: str
) -> None:
    provider = _FakeProvider()
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _search(app, headers, q)

    assert response.status_code == 422
    assert provider.calls == []


# --- user_state: del solicitante, no de otro ---------------------------------


async def test_la_fila_local_trae_el_like_del_solicitante_y_no_el_de_otro(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _artist(connection, "Grupo Prueba")
        ids["track"] = await _track(connection, artista, "Cancion Zafiro")

    await _seed(test_db_env, fill)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    liker_id, liker_headers = await _session(test_db_env, app)
    _, stranger_headers = await _session(test_db_env, app)

    async def like(connection: AsyncConnection) -> None:
        await connection.execute(
            text("INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)"),
            {"u": liker_id, "t": ids["track"]},
        )

    await _seed(test_db_env, like)

    mine = (await _search(app, liker_headers, "zafiro")).json()
    theirs = (await _search(app, stranger_headers, "zafiro")).json()

    my_state = mine["tracks"]["on_your_server"][0]["user_state"]
    assert my_state["is_liked"] is True
    assert my_state["in_library"] is True
    assert my_state["added_at"].endswith("Z")
    assert theirs["tracks"]["on_your_server"][0]["user_state"] == {
        "is_liked": False,
        "in_library": False,
        "added_at": None,
    }
