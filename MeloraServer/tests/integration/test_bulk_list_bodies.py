"""Los cuatro cuerpos de lista con `active_bulk`, `download_summary` y
el estado por fila, por HTTP contra PostgreSQL real y con dos usuarios.

Los lotes se crean con `BulkDownloadService.create_bulk` (las rutas de lotes se prueban aparte);
las lecturas van por la aplicación con el rol real. Siembra y servicios se
reutilizan de `test_bulk_download_service.py`.
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from melora.acquisition.bulk_service import ExternalBulkTrack
from melora.acquisition.models import BulkSourceKind
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from melora.providers.catalog import AlbumDetail, ArtistRef, CandidateTrack
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _insert_playlist,
    _insert_tracks,
    _like,
    _owner_execute,
    _owner_rows,
    _Services,
)

pytestmark = pytest.mark.asyncio

_LOGIN_PATH = "/api/v1/auth/login"
_PASSWORD = "correcaminos-azul-42"
_SUMMARY_KEYS = {
    "total", "available", "downloading", "queued", "needs_pick", "failed", "cancelled",
}
_BROWSE_ID = "MPREb_test"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


class _FakeProvider:
    def __init__(self, album: AlbumDetail | None = None) -> None:
        self._album = album

    async def get_album(self, browse_id: str):
        return self._album

    async def aclose(self) -> None:
        return None


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _user(settings: Settings, app: object) -> tuple[uuid.UUID, dict[str, str]]:
    username = f"bulklist-it-{uuid.uuid4().hex[:10]}"
    account = NewUser(
        username=username, email=f"{username}@example.test", password=_PASSWORD, role=Role.LISTENER
    )
    user_id = await create_user(settings, account, TEST_KEYRING)
    async with _client(app) as client:
        response = await client.post(
            _LOGIN_PATH,
            json={"username": username, "password": _PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200, response.json().get("code")
        return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _get(app: object, headers: dict[str, str], path: str) -> httpx.Response:
    async with _client(app) as client:
        return await client.get(path, headers=headers)


async def _body(app: object, headers: dict[str, str], path: str) -> dict:
    response = await _get(app, headers, path)
    assert response.status_code == 200, response.text
    return response.json()


async def _make_album(settings: Settings, track_ids: list[uuid.UUID]) -> uuid.UUID:
    album_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, "
        "release_type, edition, total_tracks, normalizer_version, created_at) "
        "SELECT :id, 'Disco', 'disco', primary_artist_id, DATE '2021-06-01', 'album', "
        "'standard', NULL, 1, now() FROM track WHERE id = :t",
        {"id": album_id, "t": track_ids[0]},
    )
    for number, track_id in enumerate(track_ids, start=1):
        await _owner_execute(
            settings,
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
            "VALUES (:a, :t, 1, :n)",
            {"a": album_id, "t": track_id, "n": number},
        )
        await _owner_execute(
            settings,
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "SELECT id, primary_artist_id, 'primary', 0 FROM track WHERE id = :t",
            {"t": track_id},
        )
    return album_id


def _row(item: dict) -> dict:
    """Las playlists envuelven la fila en `row`; el resto la sirve directa."""
    return item.get("row", item)


def _states(body: dict) -> list[str]:
    return [_row(item)["availability"] for item in body["items"]]


async def test_d83_el_lote_de_a_no_se_filtra_a_b_en_ninguna_lista(test_db_env: Settings) -> None:
    services = _Services(test_db_env, quota=2)
    app = create_app()
    try:
        user_a, headers_a = await _user(test_db_env, app)
        _, headers_b = await _user(test_db_env, app)
        tracks = await _insert_tracks(test_db_env, 4)
        album = await _make_album(test_db_env, tracks)
        playlist = await _insert_playlist(test_db_env, user_a, tracks)
        album_path = f"/api/v1/albums/{album}"
        playlist_path = f"/api/v1/me/playlists/{playlist}"

        before_b = await _body(app, headers_b, album_path)
        assert before_b["active_bulk"] is None
        assert set(before_b["download_summary"]) == _SUMMARY_KEYS

        bulk, _ = services.make()
        on_album = await bulk.create_bulk(
            user_id=user_a, session_id=None,
            source_kind=BulkSourceKind.ALBUM, source_ref=str(album),
        )
        assert on_album.bulk is not None

        after_b = await _body(app, headers_b, album_path)
        assert after_b["active_bulk"] is None
        assert after_b["download_summary"] == before_b["download_summary"]
        assert set(_states(after_b)) <= {"not_available"}, _states(after_b)

        body_a = await _body(app, headers_a, album_path)
        assert body_a["active_bulk"] is not None
        assert body_a["active_bulk"]["id"] == str(on_album.bulk.id)
        assert "queued" in _states(body_a), _states(body_a)

        # La playlist de A es privada: B no la ve (404) y por tanto no ve su lote.
        assert (await _get(app, headers_b, playlist_path)).status_code == 404
        on_playlist = await bulk.create_bulk(
            user_id=user_a, session_id=None,
            source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist),
        )
        assert on_playlist.bulk is not None
        assert (await _get(app, headers_b, playlist_path)).status_code == 404
        assert (await _body(app, headers_a, playlist_path))["active_bulk"] is not None
    finally:
        await services.dispose()


async def test_estados_acciones_y_cancelacion_en_una_playlist_con_cuota_2(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env, quota=2)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        tracks = await _insert_tracks(test_db_env, 4)
        playlist = await _insert_playlist(test_db_env, user, tracks)
        path = f"/api/v1/me/playlists/{playlist}"
        bulk, _ = services.make()
        created = await bulk.create_bulk(
            user_id=user, session_id=None,
            source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist),
        )
        assert created.bulk is not None

        body = await _body(app, headers, path)
        summary = body["download_summary"]
        assert set(summary) == _SUMMARY_KEYS
        assert summary["total"] == 4 and summary["cancelled"] == 0, summary
        assert summary["queued"] >= 2, summary
        assert sum(summary[key] for key in _SUMMARY_KEYS - {"total", "cancelled"}) == 4, summary
        assert body["track_list"]["supports_bulk_download"] is True
        assert body["active_bulk"]["id"] == str(created.bulk.id)
        assert body["active_bulk"]["state"] in {"in_progress", "waiting_for_choices"}

        items = await _owner_rows(
            test_db_env,
            "SELECT track_id, job_id, state, deferred_reason FROM bulk_download_item "
            "WHERE bulk_id = :b ORDER BY position",
            {"b": created.bulk.id},
        )
        rows = {_row(i)["track"]["id"]: _row(i) for i in body["items"]}
        deferred = [item for item in items if item["job_id"] is None]
        with_job = [item for item in items if item["job_id"] is not None]
        assert len(deferred) == 2 and len(with_job) == 2, items
        for item in deferred:
            row = rows[str(item["track_id"])]
            assert item["state"] == "deferred" and item["deferred_reason"] == "quota"
            assert row["availability"] == "queued"
            assert "cancel_own_request" not in row["available_actions"], row
        for item in with_job:
            assert "cancel_own_request" in rows[str(item["track_id"])]["available_actions"]

        await bulk.cancel_bulk(user_id=user, bulk_id=created.bulk.id)
        after = await _body(app, headers, path)
        assert after["active_bulk"] is None
        assert after["download_summary"]["cancelled"] == 4, after["download_summary"]
        assert set(_states(after)) == {"not_available"}, _states(after)
    finally:
        await services.dispose()


async def test_liked_el_resumen_cubre_toda_la_lista_y_no_la_pagina(test_db_env: Settings) -> None:
    services = _Services(test_db_env, quota=2)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        tracks = await _insert_tracks(test_db_env, 5)
        await _like(test_db_env, user, tracks)
        bulk, _ = services.make()
        created = await bulk.create_bulk(
            user_id=user, session_id=None, source_kind=BulkSourceKind.LIKED, source_ref="liked"
        )
        assert created.bulk is not None

        body = await _body(app, headers, "/api/v1/me/library/tracks?limit=2")
        assert len(body["items"]) == 2
        assert body["next_cursor"] is not None
        summary = body["download_summary"]
        assert summary["total"] == 5, summary
        assert summary["queued"] + summary["downloading"] == 5, summary
        assert summary["queued"] >= 3, summary
        assert body["active_bulk"]["id"] == str(created.bulk.id)
        assert body["track_list"]["supports_bulk_download"] is True

        await bulk.cancel_bulk(user_id=user, bulk_id=created.bulk.id)
        after = await _body(app, headers, "/api/v1/me/library/tracks?limit=2")
        assert after["download_summary"]["cancelled"] == 5, after["download_summary"]
        assert after["active_bulk"] is None
    finally:
        await services.dispose()


async def test_album_externo_filas_del_proveedor_en_matching_sin_clave_track(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env, quota=2)
    candidates = tuple(
        CandidateTrack(
            video_id=f"vid{index:08d}",
            title=f"Pista {index}",
            artists=(ArtistRef("Grupo Externo"),),
            album_title="Disco Externo",
            duration_s=180,
            video_type="MUSIC_VIDEO_TYPE_ATV",
        )
        for index in range(3)
    )
    album = AlbumDetail(
        browse_id=_BROWSE_ID, title="Disco Externo", artists=(ArtistRef("Grupo Externo"),),
        year=2020, tracks=candidates,
    )
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(album))
    try:
        user, headers = await _user(test_db_env, app)
        _, headers_b = await _user(test_db_env, app)
        path = f"/api/v1/albums/ytm:{_BROWSE_ID}"
        before = await _body(app, headers, path)
        assert before["track_list"]["kind"] == "external_album"
        assert before["download_summary"]["total"] == 3

        bulk, _ = services.make()
        created = await bulk.create_bulk(
            user_id=user, session_id=None,
            source_kind=BulkSourceKind.EXTERNAL_ALBUM, source_ref=f"ytmusic:{_BROWSE_ID}",
            external_tracks=[
                ExternalBulkTrack(video_id=c.video_id, display_snapshot={"title": c.title})
                for c in candidates
            ],
            acknowledge_deferral=True,
        )
        assert created.bulk is not None

        body = await _body(app, headers, path)
        assert body["track_list"]["supports_bulk_download"] is True
        assert body["download_summary"]["total"] == 3
        assert set(body["download_summary"]) == _SUMMARY_KEYS
        assert body["active_bulk"]["id"] == str(created.bulk.id)
        rows = body["items"]
        assert len(rows) == 3
        for row in rows:
            assert "track" not in row, row
            assert row["download_state"] == "matching", row

        other = await _body(app, headers_b, path)
        assert other["active_bulk"] is None
        assert all(row["download_state"] != "matching" for row in other["items"])
    finally:
        await services.dispose()


async def test_active_bulk_es_null_si_todos_los_items_estan_resueltos_aunque_el_lote_siga_active(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env, quota=2)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        tracks = await _insert_tracks(test_db_env, 2)
        playlist = await _insert_playlist(test_db_env, user, tracks)
        path = f"/api/v1/me/playlists/{playlist}"
        bulk, _ = services.make()
        created = await bulk.create_bulk(
            user_id=user, session_id=None,
            source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist),
        )
        assert created.bulk is not None
        assert (await _body(app, headers, path))["active_bulk"] is not None

        # El drenador no ha corrido: los items se cierran a mano y el lote sigue `active`.
        await _owner_execute(
            test_db_env,
            "UPDATE bulk_download_item SET state = 'failed' WHERE bulk_id = :b",
            {"b": created.bulk.id},
        )
        request_state = await _owner_rows(
            test_db_env, "SELECT state FROM bulk_download_request WHERE id = :b",
            {"b": created.bulk.id},
        )
        assert request_state[0]["state"] == "active"
        assert (await _body(app, headers, path))["active_bulk"] is None

        await _owner_execute(
            test_db_env,
            "UPDATE bulk_download_item SET state = 'fulfilled' WHERE bulk_id = :b",
            {"b": created.bulk.id},
        )
        assert (await _body(app, headers, path))["active_bulk"] is None
    finally:
        await services.dispose()
