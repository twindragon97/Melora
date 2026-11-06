"""Las filas de lista llevan el progreso del job propio `downloading` (M14, D-224).

Un job `downloading` con bytes sembrados: quien lo pidió ve `download_progress`
en el álbum y en su playlist; otro usuario, con las mismas pistas, ve `null`
(D-83).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import JobPhase
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from melora.realtime.listener import ProgressNotice
from tests.integration.test_catalog_own_download_state import (
    _TRUNCATE,
    _cabecera,
    _client,
    _owner_execute,
    _seed_album_con_una_pista,
)

pytestmark = pytest.mark.asyncio

_PASSWORD = "correcaminos-azul-42"
_PREFIX = "syncq1-"


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    async def clean() -> None:
        await _owner_execute(test_db_env, _TRUNCATE)
        await _owner_execute(test_db_env, "TRUNCATE audit_event")
        await _owner_execute(
            test_db_env, f"DELETE FROM app_user WHERE username LIKE '{_PREFIX}%'"
        )

    await apply_migrations()
    await clean()
    yield
    await clean()


async def _account(settings: Settings, label: str) -> tuple[NewUser, uuid.UUID]:
    name = f"{_PREFIX}{label}-{uuid.uuid4().hex[:8]}"
    new_user = NewUser(
        username=name, email=f"{name}@example.test", password=_PASSWORD, role=Role.LISTENER
    )
    return new_user, await create_user(settings, new_user, TEST_KEYRING)


async def _login(client: httpx.AsyncClient, account: NewUser) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": account.username, "password": _PASSWORD, "remember_device": False},
    )
    assert response.status_code == 200, response.text
    return _cabecera(response.json()["access_token"])


async def _seed_downloading_job(
    settings: Settings, *, track_id: uuid.UUID, variant_key: str, user_id: uuid.UUID
) -> uuid.UUID:
    job_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state, "
                    "created_at, first_eligible_at, bytes_done, bytes_total) "
                    "VALUES (:id, :track_id, :variant_key, 'downloading', :now, :now, 50, 200)"
                ),
                {"id": job_id, "track_id": track_id, "variant_key": variant_key, "now": now},
            )
            await connection.execute(
                text(
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                    "VALUES (:id, :job_id, :user_id, 'explicit_download', 'active')"
                ),
                {"id": uuid.uuid4(), "job_id": job_id, "user_id": user_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO job_attempt (id, job_id, attempt_no, worker_id, source_ref) "
                    "VALUES (gen_random_uuid(), :job_id, 1, 'w', 'x')"
                ),
                {"job_id": job_id},
            )
    finally:
        await engine.dispose()
    return job_id


async def _playlist_row(client: httpx.AsyncClient, headers: dict[str, str], track_id: uuid.UUID):
    created = await client.post("/api/v1/me/playlists", json={"name": "Mia"}, headers=headers)
    assert created.status_code == 201, created.text
    playlist_id = created.json()["id"]
    added = await client.post(
        f"/api/v1/me/playlists/{playlist_id}/items",
        json={"track_id": str(track_id)},
        headers=headers,
    )
    assert added.status_code in (200, 201), added.text
    detail = await client.get(f"/api/v1/me/playlists/{playlist_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    return detail.json()["items"][0]["row"]


async def test_album_y_playlist_llevan_el_progreso_propio_y_no_el_ajeno(
    test_db_env: Settings,
) -> None:
    album_id, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "propia")
    stranger, _ = await _account(test_db_env, "ajena")
    await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        owner_headers = await _login(client, owner)
        stranger_headers = await _login(client, stranger)
        owner_album = await client.get(f"/api/v1/albums/{album_id}", headers=owner_headers)
        stranger_album = await client.get(f"/api/v1/albums/{album_id}", headers=stranger_headers)
        owner_playlist_row = await _playlist_row(client, owner_headers, track_id)
        stranger_playlist_row = await _playlist_row(client, stranger_headers, track_id)

    expected = {
        "progress_percent": 25.0,
        "downloaded_bytes": 50,
        "total_bytes": 200,
        "speed_bytes_per_second": None,
        "eta_seconds": None,
        "phase": None,
        "state": "downloading",
    }
    owner_album_row = owner_album.json()["items"][0]
    assert owner_album_row["availability"] == "downloading"
    assert owner_album_row["download_progress"] == expected
    assert owner_playlist_row["download_progress"] == expected
    # M14 QF3: el job propio vivo lo marca; el ajeno no.
    assert owner_album_row["acquisition_job"] is True
    assert owner_playlist_row["acquisition_job"] is True
    assert stranger_album.json()["items"][0]["acquisition_job"] is False
    assert stranger_playlist_row["acquisition_job"] is False

    assert stranger_album.json()["items"][0]["download_progress"] is None
    assert stranger_playlist_row["availability"] == "not_available"
    assert stranger_playlist_row["download_progress"] is None


def _notice(job_id: uuid.UUID, *, attempt_no: int) -> ProgressNotice:
    return ProgressNotice(
        job_id=job_id,
        attempt_no=attempt_no,
        seq=9,
        bytes_done=150,
        bytes_total=200,
        phase=JobPhase.INGESTING,
    )


async def test_playlist_sirve_el_aviso_del_intento_actual_con_fase_y_no_el_de_otro_intento(
    test_db_env: Settings,
) -> None:
    """M19 S7a2: las filas de las listas aplican la misma proyección que `view=rows`."""
    _, track_id, variant_key = await _seed_album_con_una_pista(test_db_env)
    owner, owner_id = await _account(test_db_env, "propia")
    job_id = await _seed_downloading_job(
        test_db_env, track_id=track_id, variant_key=variant_key, user_id=owner_id
    )

    app = create_app(settings=test_db_env)
    cache = app.state.realtime.progress_cache
    async with _client(app) as client:
        headers = await _login(client, owner)
        cache.update(_notice(job_id, attempt_no=1))
        served = await _playlist_row(client, headers, track_id)
        cache.discard(job_id)
        cache.update(_notice(job_id, attempt_no=7))
        other_attempt = await _playlist_row(client, headers, track_id)

    assert served["download_progress"]["downloaded_bytes"] == 150
    assert served["download_progress"]["progress_percent"] == 75.0
    assert served["download_progress"]["phase"] == "ingesting"
    assert served["download_progress"]["state"] == "downloading"
    assert other_attempt["download_progress"]["downloaded_bytes"] == 50
    assert other_attempt["download_progress"]["phase"] is None
