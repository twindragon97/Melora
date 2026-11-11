"""M24c-6 S7b: `store.move_requesters_to_job` mueve solicitantes de un failed a su destino."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import store
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)
_PREFIX = "acq-mover-"


async def _owner_execute(settings: Settings, sql: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, f"DELETE FROM app_user WHERE username LIKE '{_PREFIX}%'")
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, f"DELETE FROM app_user WHERE username LIKE '{_PREFIX}%'")


async def _user(connection, suffix: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO app_user (id, username, email, display_name, password_hash, "
            "role, status, created_at, updated_at, subject_digest, digest_key_version) "
            "VALUES (:id, :username, :email, 'M', "
            "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
            "'listener', 'active', now(), now(), "
            "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)"
        ),
        {"id": user_id, "username": _PREFIX + suffix, "email": f"{_PREFIX}{suffix}@example.test"},
    )
    return user_id


async def _requester(connection, job_id, user_id, state, origin, requested_at) -> None:
    await connection.execute(
        text(
            "INSERT INTO job_requester (id, job_id, user_id, origin, state, requested_at) "
            "VALUES (:id, :job_id, :user_id, :origin, :state, :requested_at)"
        ),
        {
            "id": uuid.uuid4(), "job_id": job_id, "user_id": user_id,
            "origin": origin, "state": state, "requested_at": requested_at,
        },
    )


async def test_mueve_solicitantes_conservando_estado_y_cierra_los_de_failed(
    test_db_env: Settings,
) -> None:
    now = datetime.now(timezone.utc)
    past = now - timedelta(days=2)
    failed_id, live_id, track_id, artist_id = (uuid.uuid4() for _ in range(4))
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as c:
            await c.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:id, 'A', 'a', 1, :now)"
                ),
                {"id": artist_id, "now": now},
            )
            await c.execute(
                text(
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
                    "duration_ms_canonical, version_type, explicitness, version_label, "
                    "is_official_audio, variant_key, normalizer_version, created_at) "
                    "VALUES (:id, 'T', 't', :a, 200000, 'original', 'explicit', '', true, 'v1', 1, :now)"
                ),
                {"id": track_id, "a": artist_id, "now": now},
            )
            for job_id, state in ((failed_id, "failed"), (live_id, "queued")):
                await c.execute(
                    text(
                        "INSERT INTO acquisition_job (id, track_id, variant_key, state, "
                        "created_at, first_eligible_at, terminal_at, cancel_requested) "
                        "VALUES (:id, :t, 'v1', :s, :now, :now, "
                        ":term, :cr)"
                    ),
                    {"id": job_id, "t": track_id, "s": state, "now": now,
                     "term": now if state == "failed" else None,
                     "cr": state == "queued"},
                )
            u_active, u_paused, u_cancelled, u_both = [
                await _user(c, n) for n in ("a", "p", "c", "b")
            ]
            await _requester(c, failed_id, u_active, "active", "explicit_download", past)
            await _requester(c, failed_id, u_paused, "paused", "download_all", past)
            await _requester(c, failed_id, u_cancelled, "cancelled", "download_all", past)
            await _requester(c, failed_id, u_both, "active", "download_all", past)
            await _requester(c, live_id, u_both, "paused", "explicit_download", now)

        async with engine.begin() as c:
            moved = await store.move_requesters_to_job(
                c, from_job_id=failed_id, to_job_id=live_id
            )

        async with engine.connect() as c:
            rows = (
                await c.execute(
                    text(
                        "SELECT job_id, user_id, state, origin, requested_at "
                        "FROM job_requester"
                    )
                )
            ).all()
            cancel_requested = (
                await c.execute(
                    text("SELECT cancel_requested FROM acquisition_job WHERE id = :i"),
                    {"i": live_id},
                )
            ).scalar_one()
    finally:
        await engine.dispose()

    by_job = {(r.job_id, r.user_id): r for r in rows}
    assert moved.row_count == 3
    assert set(moved.user_ids) == {u_active, u_paused, u_both}

    assert by_job[(live_id, u_active)].state == "active"
    assert by_job[(live_id, u_active)].origin == "explicit_download"
    assert by_job[(live_id, u_active)].requested_at == past
    assert by_job[(live_id, u_paused)].state == "paused"
    assert by_job[(live_id, u_paused)].origin == "download_all"
    assert (live_id, u_cancelled) not in by_job
    # La fila viva previa del destino se respeta.
    assert by_job[(live_id, u_both)].state == "paused"
    assert by_job[(live_id, u_both)].origin == "explicit_download"

    for user in (u_active, u_paused, u_both):
        assert by_job[(failed_id, user)].state == "cancelled"
    assert by_job[(failed_id, u_cancelled)].state == "cancelled"
    assert cancel_requested is False
