"""Videoclip a audio contra PostgreSQL real (`melora_ci`), sin red.

1. La página externa de álbum cambia un videoclip (OMV) por su audio (ATV) y, si ese
   audio ya está en el catálogo, la fila sale como del catálogo (el defecto del owner:
   «Thunderstruck» salía externa por traer el `video_id` del videoclip).
2. El clic de descarga sobre un OMV da 422 `video_not_audio` sin escribir nada.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import normalize_v1
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from melora.providers.catalog import AlbumDetail, ArtistRef, CandidateTrack, SongDetails

_LOGIN_PATH = "/api/v1/auth/login"
_CLICK_PATH = "/api/v1/me/downloads/search-result"
_PASSWORD = "correcaminos-azul-42"
_ATV = "MUSIC_VIDEO_TYPE_ATV"
_OMV = "MUSIC_VIDEO_TYPE_OMV"

_ALBUM_ID = "MPREb_abc123XYZ"
_AUDIO_PLAYLIST_ID = "OLAK5uy_" + "a" * 33
_THUNDERSTRUCK_OMV = "v2AC41dglnM"
_THUNDERSTRUCK_ATV = "lhg9bYNLvOg"

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)


def _track(video_id: str, title: str, video_type: str, duration_s: int) -> CandidateTrack:
    return CandidateTrack(
        video_id=video_id,
        title=title,
        artists=(ArtistRef("AC/DC"),),
        album_title="The Razors Edge",
        duration_s=duration_s,
        video_type=video_type,
    )


class _AlbumProvider:
    def __init__(self) -> None:
        self.audio_calls: list[str] = []

    async def get_album(self, browse_id: str) -> AlbumDetail:
        return AlbumDetail(
            browse_id=_ALBUM_ID,
            title="The Razors Edge",
            artists=(ArtistRef("AC/DC"),),
            year=1990,
            tracks=(
                _track(_THUNDERSTRUCK_OMV, "Thunderstruck", _OMV, 292),
                _track("otraAudio01", "Fire Your Guns", _ATV, 173),
            ),
            audio_playlist_id=_AUDIO_PLAYLIST_ID,
        )

    async def get_album_audio_tracks(self, playlist_id, *, expected_count, fallback_artists):
        self.audio_calls.append(playlist_id)
        return (
            _track(_THUNDERSTRUCK_ATV, "Thunderstruck", _ATV, 292),
            _track("otraAudio01", "Fire Your Guns", _ATV, 173),
        )

    async def search_tracks(self, query: str, *, limit: int, kind=None):
        return ()

    async def search_artists(self, query: str, *, limit: int):
        return ()

    async def search_albums(self, query: str, *, limit: int):
        return ()

    async def aclose(self) -> None:
        return None


class _OmvClickProvider:
    def __init__(self) -> None:
        self.detail_calls: list[str] = []

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.detail_calls.append(video_id)
        return SongDetails(
            video_id=video_id,
            title="Thunderstruck",
            author="AC/DC",
            duration_s=292,
            video_type=_OMV,
            playability_status="OK",
        )

    async def search_tracks(self, query: str, *, limit: int, kind=None):
        return ()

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


async def _scalar(settings: Settings, sql: str) -> int:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return int((await connection.execute(text(sql))).scalar_one())
    finally:
        await engine.dispose()


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _session(settings: Settings, app: object) -> dict[str, str]:
    name = f"user-{uuid.uuid4().hex[:12]}"
    account = NewUser(
        username=name, email=f"{name}@example.test", password=_PASSWORD, role=Role.LISTENER
    )
    await create_user(settings, account, TEST_KEYRING)
    async with _client(app) as client:
        response = await client.post(
            _LOGIN_PATH,
            json={"username": name, "password": _PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200, response.json().get("code")
        return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _seed_confirmed_thunderstruck(settings: Settings) -> uuid.UUID:
    """Pista con audio `available` y la grabación del ATV (lo que dejó una descarga previa)."""
    artist_id, track_id, asset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, "
        "created_at) VALUES (:id, 'AC/DC', :n, NULL, 1, now())",
        {"id": artist_id, "n": normalize_v1("AC/DC")},
    )
    await _owner_execute(
        settings,
        "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
        "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
        "remaster_year, is_official_audio, variant_key, normalizer_version, merged_into_id, "
        "created_at) VALUES (:id, 'Thunderstruck', :n, :a, 292000, NULL, 'original', "
        "'unknown', '', NULL, true, :vk, 1, NULL, now())",
        {
            "id": track_id,
            "n": normalize_v1("Thunderstruck"),
            "a": artist_id,
            "vk": uuid.uuid4().hex,
        },
    )
    await _owner_execute(
        settings,
        "INSERT INTO track_artist (track_id, artist_id, role, position) "
        "VALUES (:t, :a, 'primary', 0)",
        {"t": track_id, "a": artist_id},
    )
    await _owner_execute(
        settings,
        "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, container, "
        "codec, bitrate_bps, sample_rate_hz, channels, duration_ms_measured, source_kind, "
        "source_ref, acquired_at, acquired_by_source_id, state) "
        "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, 292000, "
        "'youtube_music', 'x', now(), NULL, 'available')",
        {"id": asset_id, "sha": uuid.uuid4().hex},
    )
    await _owner_execute(
        settings,
        "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
        "VALUES (:t, :a, true, 'auto', now())",
        {"t": track_id, "a": asset_id},
    )
    await _owner_execute(
        settings,
        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
        "VALUES (:id, :t, :v, 'asserted')",
        {"id": uuid.uuid4(), "t": track_id, "v": _THUNDERSTRUCK_ATV},
    )
    return track_id


async def test_el_videoclip_del_album_sale_como_fila_del_catalogo_por_su_version_de_audio(
    test_db_env: Settings,
) -> None:
    track_id = await _seed_confirmed_thunderstruck(test_db_env)
    provider = _AlbumProvider()
    app = create_app(catalog_provider_factory=lambda: provider)
    headers = await _session(test_db_env, app)

    async with _client(app) as client:
        response = await client.get(f"/api/v1/albums/ytm:{_ALBUM_ID}", headers=headers)

    assert response.status_code == 200, response.text
    rows = response.json()["items"]
    assert provider.audio_calls == [_AUDIO_PLAYLIST_ID]
    assert len(rows) == 2
    assert rows[0]["track_id"] == str(track_id)
    assert _THUNDERSTRUCK_OMV not in response.text
    assert rows[1]["video_id"] == "otraAudio01"
    assert "track_id" not in rows[1]


async def test_clic_sobre_un_videoclip_da_422_video_not_audio_sin_escribir(
    test_db_env: Settings,
) -> None:
    provider = _OmvClickProvider()
    app = create_app(catalog_provider_factory=lambda: provider)
    headers = await _session(test_db_env, app)

    async with _client(app) as client:
        response = await client.post(
            _CLICK_PATH, json={"video_id": _THUNDERSTRUCK_OMV}, headers=headers
        )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "video_not_audio"
    assert provider.detail_calls == [_THUNDERSTRUCK_OMV]
    assert await _scalar(test_db_env, "SELECT count(*) FROM track") == 0
    assert await _scalar(test_db_env, "SELECT count(*) FROM track_recording") == 0
    assert await _scalar(test_db_env, "SELECT count(*) FROM acquisition_job") == 0
