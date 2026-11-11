"""`POST /api/v1/me/downloads/search-result` con `on_failed` (M19 S10-IT, ADR-0020 6).

Aplicación real, rol real y PostgreSQL (`melora_ci`); el proveedor es un doble
sin red. Se siembra con un clic de verdad (materializa la pista T y su job J) y
se deja J en `failed` con SQL de propietario; después se repite el clic.
"""

from __future__ import annotations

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
from melora.providers.catalog import SongDetails

_LOGIN_PATH = "/api/v1/auth/login"
_CLICK_PATH = "/api/v1/me/downloads/search-result"
_PASSWORD = "correcaminos-azul-42"
_VIDEO = "AAAAAAAAAAA"
_PREVIOUS_ATTEMPTS = 3

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)


class _FakeProvider:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.calls.append(video_id)
        return SongDetails(
            video_id=video_id,
            title="Cancion Externa",
            author="Grupo Externo",
            duration_s=200,
            video_type="MUSIC_VIDEO_TYPE_ATV",
            playability_status="OK",
        )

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


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _session(settings: Settings, app: object) -> dict[str, str]:
    name = f"user-{uuid.uuid4().hex[:12]}"
    await create_user(
        settings,
        NewUser(username=name, email=f"{name}@example.test", password=_PASSWORD, role=Role.LISTENER),
        TEST_KEYRING,
    )
    async with _client(app) as client:
        response = await client.post(
            _LOGIN_PATH,
            json={"username": name, "password": _PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200, response.json().get("code")
        return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _click(app: object, headers: dict[str, str], **extra: object) -> httpx.Response:
    async with _client(app) as client:
        return await client.post(
            _CLICK_PATH, json={"video_id": _VIDEO, **extra}, headers=headers
        )


async def _jobs(settings: Settings) -> list:
    return await _rows(
        settings,
        "SELECT id, state, attempts, failure_class, terminal_at FROM acquisition_job ORDER BY id",
    )


async def _failed_job_after_first_click(settings: Settings, app: object) -> tuple[dict[str, str], uuid.UUID]:
    headers = await _session(settings, app)
    first = await _click(app, headers)
    assert first.status_code == 202, first.json()
    (job_id,) = [row.id for row in await _jobs(settings)]
    await _owner_execute(
        settings,
        "UPDATE acquisition_job SET state = 'failed', attempts = :n, "
        "failure_class = 'not_found', failure_reason = 'sembrado', terminal_at = now() "
        "WHERE id = :j",
        {"n": _PREVIOUS_ATTEMPTS, "j": job_id},
    )
    return headers, job_id


async def test_el_mismo_clic_sin_on_failed_da_previous_failure_skipped_sin_tocar_el_job(
    test_db_env: Settings,
) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    headers, job_id = await _failed_job_after_first_click(test_db_env, app)
    before = await _jobs(test_db_env)

    response = await _click(app, headers)

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["result"] == "previous_failure_skipped"
    assert body["download"]["state"] == "failed"
    assert await _jobs(test_db_env) == before
    assert [row.id for row in before] == [job_id]
    assert before[0].state == "failed"
    assert before[0].attempts == _PREVIOUS_ATTEMPTS


async def test_on_failed_skip_explicito_se_comporta_como_el_defecto(
    test_db_env: Settings,
) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    headers, _ = await _failed_job_after_first_click(test_db_env, app)
    before = await _jobs(test_db_env)

    response = await _click(app, headers, on_failed="skip")

    assert response.status_code == 200, response.json()
    assert response.json()["result"] == "previous_failure_skipped"
    assert await _jobs(test_db_env) == before


async def test_el_mismo_clic_con_on_failed_retry_abre_un_job_nuevo_y_deja_el_fallido_intacto(
    test_db_env: Settings,
) -> None:
    """ADR-0005 (enmienda 2026-11-11): el reintento crea un job nuevo; el viejo sigue `failed`
    y la fila del solicitante sobre el viejo queda `cancelled`."""
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    headers, job_id = await _failed_job_after_first_click(test_db_env, app)

    response = await _click(app, headers, on_failed="retry")

    assert response.status_code == 202, response.json()
    body = response.json()
    assert body["result"] == "accepted"  # admisión uniforme: nunca "created"/"joined"
    assert body["download"]["state"] != "failed"
    new_job_id = uuid.UUID(str(body["download"]["job_id"]))
    assert new_job_id != job_id
    jobs = {row.id: row for row in await _jobs(test_db_env)}
    assert set(jobs) == {job_id, new_job_id}
    assert jobs[new_job_id].state == "queued"
    assert jobs[new_job_id].attempts == 0
    assert jobs[job_id].state == "failed"
    assert jobs[job_id].attempts == _PREVIOUS_ATTEMPTS
    assert jobs[job_id].failure_class == "not_found"
    old_requesters = await _rows(
        test_db_env, "SELECT state FROM job_requester WHERE job_id = :j", {"j": job_id}
    )
    assert [row.state for row in old_requesters] == ["cancelled"]


async def test_on_failed_invalido_da_422_sin_tocar_el_job(test_db_env: Settings) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider())
    headers, _ = await _failed_job_after_first_click(test_db_env, app)
    before = await _jobs(test_db_env)

    response = await _click(app, headers, on_failed="siempre")

    assert response.status_code == 422
    assert await _jobs(test_db_env) == before
