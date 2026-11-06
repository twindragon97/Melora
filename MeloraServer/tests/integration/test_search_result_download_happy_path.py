"""`POST /api/v1/me/downloads/search-result`, **camino feliz** (M7 T7, `m7-search.md` §3.1.4).

Aplicación real, rol real y PostgreSQL (`melora_ci`); el proveedor es un doble
sin red que sirve tanto `get_song_details` (el clic) como `search_tracks` (la
búsqueda), para poder comprobar la costura entre ambas: lo que el clic escribe
es lo que la búsqueda tiene que ver después (S11, S13 y S17).
"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from melora.providers.catalog import ArtistRef, CandidateTrack, SongDetails

_LOGIN_PATH = "/api/v1/auth/login"
_CLICK_PATH = "/api/v1/me/downloads/search-result"
_SEARCH_PATH = "/api/v1/search"
_PASSWORD = "correcaminos-azul-42"
_ATV = "MUSIC_VIDEO_TYPE_ATV"
_VIDEO = "AAAAAAAAAAA"
_TITLE = "Cancion Externa"
_ARTIST = "Grupo Externo"

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)


class _FakeProvider:
    """Sirve el clic (`get_song_details`) y la búsqueda (`search_tracks`) con el mismo vídeo."""

    def __init__(self) -> None:
        self.detail_calls: list[str] = []

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.detail_calls.append(video_id)
        return SongDetails(
            video_id=video_id,
            title=_TITLE,
            author=_ARTIST,
            duration_s=200,
            video_type=_ATV,
            playability_status="OK",
        )

    async def search_tracks(self, query: str, *, limit: int, kind=None):
        return (
            CandidateTrack(
                video_id=_VIDEO,
                title=_TITLE,
                artists=(ArtistRef(_ARTIST),),
                album_title=None,
                duration_s=200,
                video_type=_ATV,
            ),
        )

    async def search_artists(self, query: str, *, limit: int):
        return ()

    async def search_albums(self, query: str, *, limit: int):
        return ()

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


async def _owner_execute(settings: Settings, sql: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _rows(settings: Settings, sql: str, params: dict | None = None) -> list:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return list((await connection.execute(text(sql), params or {})).all())
    finally:
        await engine.dispose()


async def _count(settings: Settings, table: str) -> int:
    return int((await _rows(settings, f"SELECT count(*) FROM {table}"))[0][0])


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _session(settings: Settings, app: object) -> tuple[uuid.UUID, dict[str, str]]:
    name = f"user-{uuid.uuid4().hex[:12]}"
    account = NewUser(
        username=name, email=f"{name}@example.test", password=_PASSWORD, role=Role.LISTENER
    )
    user_id = await create_user(settings, account, TEST_KEYRING)
    async with _client(app) as client:
        response = await client.post(
            _LOGIN_PATH,
            json={"username": name, "password": _PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200, response.json().get("code")
        return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _click(app: object, headers: dict[str, str]) -> httpx.Response:
    async with _client(app) as client:
        return await client.post(_CLICK_PATH, json={"video_id": _VIDEO}, headers=headers)


async def _search(app: object, headers: dict[str, str]) -> dict:
    async with _client(app) as client:
        response = await client.get(_SEARCH_PATH, params={"q": _TITLE}, headers=headers)
    assert response.status_code == 200
    return response.json()


async def _seed_available_asset(settings: Settings) -> None:
    """El audio ya descargado de la única pista, con el rol propietario."""
    track_id = (await _rows(settings, "SELECT id FROM track"))[0][0]
    asset_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, container, "
        "codec, bitrate_bps, sample_rate_hz, channels, duration_ms_measured, source_kind, "
        "source_ref, acquired_at, acquired_by_source_id, state) "
        "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, 200000, "
        "'youtube_music', 'x', now(), NULL, 'available')",
        {"id": asset_id, "sha": uuid.uuid4().hex},
    )
    await _owner_execute(
        settings,
        "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
        "VALUES (:t, :a, true, 'auto', now())",
        {"t": track_id, "a": asset_id},
    )


async def _audit_actions(settings: Settings, user_id: uuid.UUID) -> list[str]:
    rows = await _rows(
        settings,
        "SELECT action FROM audit_event WHERE actor_user_id = :u "
        "AND action LIKE 'catalog.search_result.%'",
        {"u": user_id},
    )
    return [row[0] for row in rows]


# --- 1. Materializar y descargar -------------------------------------------


async def test_un_clic_rs_crea_pista_recording_manual_auditoria_job_y_requester(
    test_db_env: Settings,
) -> None:
    provider = _FakeProvider()
    app = create_app(catalog_provider_factory=lambda: provider)
    user_a, headers_a = await _session(test_db_env, app)

    response = await _click(app, headers_a)

    assert response.status_code == 202, response.text
    assert response.json()["result"] == "accepted"
    assert provider.detail_calls == [_VIDEO]
    assert await _count(test_db_env, "track") == 1
    recordings = await _rows(
        test_db_env, "SELECT video_id, confidence, resolution_id FROM track_recording"
    )
    assert [tuple(row) for row in recordings] == [(_VIDEO, "matched_manual", None)]
    assert await _audit_actions(test_db_env, user_a) == ["catalog.search_result.confirmed"]
    assert await _count(test_db_env, "acquisition_job") == 1
    requesters = await _rows(test_db_env, "SELECT user_id, origin, state FROM job_requester")
    assert [tuple(row) for row in requesters] == [(user_a, "explicit_download", "active")]
    track_id = (await _rows(test_db_env, "SELECT id FROM track"))[0][0]
    assert response.json()["download"]["track_id"] == str(track_id)


# --- 2. Dos usuarios sobre el mismo video_id --------------------------------


async def test_el_clic_de_b_despues_es_r0_accepted_con_una_pista_un_job_y_dos_requesters(
    test_db_env: Settings,
) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    user_a, headers_a = await _session(test_db_env, app)
    user_b, headers_b = await _session(test_db_env, app)

    first = await _click(app, headers_a)
    second = await _click(app, headers_b)

    assert (first.status_code, first.json()["result"]) == (202, "accepted")
    assert (second.status_code, second.json()["result"]) == (202, "accepted"), second.text
    assert await _count(test_db_env, "track") == 1
    assert await _count(test_db_env, "acquisition_job") == 1
    requesters = await _rows(test_db_env, "SELECT user_id FROM job_requester")
    assert {row[0] for row in requesters} == {user_a, user_b}
    assert len(requesters) == 2
    assert await _audit_actions(test_db_env, user_a) == ["catalog.search_result.confirmed"]
    assert await _audit_actions(test_db_env, user_b) == ["catalog.search_result.reused"]
    assert first.json()["download"]["job_id"] == second.json()["download"]["job_id"]


# --- 3. already_in_pool -----------------------------------------------------


async def test_con_el_audio_ya_available_el_clic_da_already_in_pool_sin_job_nuevo(
    test_db_env: Settings,
) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    await _click(app, headers_a)
    await _seed_available_asset(test_db_env)
    jobs_before = await _count(test_db_env, "acquisition_job")
    requesters_before = await _count(test_db_env, "job_requester")
    track_id = (await _rows(test_db_env, "SELECT id FROM track"))[0][0]

    response = await _click(app, headers_b)

    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body.pop("version"), int)
    assert body == {
        "result": "already_in_pool",
        "track": {"id": str(track_id), "availability": "available"},
    }
    assert await _count(test_db_env, "acquisition_job") == jobs_before
    assert await _count(test_db_env, "job_requester") == requesters_before


# --- 4. La forma de R0 y la de RS es la misma -------------------------------


async def test_el_cuerpo_de_r0_y_el_de_rs_tienen_las_mismas_claves(test_db_env: Settings) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)

    created = (await _click(app, headers_a)).json()
    joined = (await _click(app, headers_b)).json()

    assert created["result"] == joined["result"] == "accepted"
    assert set(created) == set(joined) == {"result", "version", "download"}
    assert set(created["download"]) == set(joined["download"])
    assert set(created["download"]) >= {"job_id", "track_id", "variant_key", "state", "percent"}
    assert created["download"]["track_id"] == joined["download"]["track_id"]


# --- 5. Costura con la búsqueda ---------------------------------------------


def _local_ids(body: dict) -> list[str]:
    return [row["track_id"] for row in body["tracks"]["on_your_server"]]


def _external_rows(body: dict) -> list[dict]:
    return body["tracks"]["not_on_your_server_yet"]


async def test_tras_el_clic_la_busqueda_la_pone_en_on_your_server_solo_para_quien_la_pidio(
    test_db_env: Settings,
) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    assert (await _click(app, headers_a)).status_code == 202
    track_id = str((await _rows(test_db_env, "SELECT id FROM track"))[0][0])

    for_a = await _search(app, headers_a)
    for_b = await _search(app, headers_b)

    assert _local_ids(for_a) == [track_id]
    assert _external_rows(for_a) == []
    assert _local_ids(for_b) == []
    external_b = _external_rows(for_b)
    assert [row["video_id"] for row in external_b] == [_VIDEO]
    assert "track_id" not in external_b[0]

    await _seed_available_asset(test_db_env)

    after_a = await _search(app, headers_a)
    after_b = await _search(app, headers_b)
    for body in (after_a, after_b):
        assert _local_ids(body) == [track_id]
        assert _external_rows(body) == []


# --- 6. Sin created_at ------------------------------------------------------


async def test_la_respuesta_del_clic_no_lleva_created_at_de_pista_ni_de_artista(
    test_db_env: Settings,
) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)

    for response in (await _click(app, headers_a), await _click(app, headers_b)):
        assert "created_at" not in json.dumps(response.json())
