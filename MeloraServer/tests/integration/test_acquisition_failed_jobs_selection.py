"""M24c-6 S7d: `lock_retryable_failed_jobs` selecciona y bloquea los fallidos reintentables."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import failed_jobs_selection
from melora.acquisition.failed_jobs_selection import (
    RetryCountChangedError,
    RetryTooManyError,
    lock_retryable_failed_jobs,
)
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)
_PREFIX = "acq-retrysel-"


async def _owner_execute(settings: Settings, sql: str) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql))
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


async def _failed_job(
    connection,
    suffix: str,
    requester_user: uuid.UUID,
    *,
    failure_class: str = "transient",
    available: bool = False,
) -> uuid.UUID:
    now = datetime.now(timezone.utc)
    artist_id, track_id, job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
            "VALUES (:id, 'A', :n, 1, :now)"
        ),
        {"id": artist_id, "n": f"a{suffix}", "now": now},
    )
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, version_type, explicitness, version_label, "
            "is_official_audio, variant_key, normalizer_version, created_at) "
            "VALUES (:id, 'T', 't', :a, 200000, 'original', 'explicit', '', true, :v, 1, :now)"
        ),
        {"id": track_id, "a": artist_id, "v": f"v{suffix}", "now": now},
    )
    await connection.execute(
        text(
            "INSERT INTO acquisition_job (id, track_id, variant_key, state, failure_class, "
            "created_at, first_eligible_at, terminal_at) "
            "VALUES (:id, :t, :v, 'failed', :fc, :now, :now, :now)"
        ),
        {"id": job_id, "t": track_id, "v": f"v{suffix}", "fc": failure_class, "now": now},
    )
    await connection.execute(
        text(
            "INSERT INTO job_requester (id, job_id, user_id, origin, state, requested_at) "
            "VALUES (:id, :j, :u, 'explicit_download', 'active', :now)"
        ),
        {"id": uuid.uuid4(), "j": job_id, "u": requester_user, "now": now},
    )
    if available:
        asset_id = uuid.uuid4()
        await connection.execute(
            text(
                "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, "
                "container, codec, bitrate_bps, sample_rate_hz, channels, "
                "duration_ms_measured, source_kind, source_ref, acquired_at, "
                "acquired_by_source_id, state) "
                "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, "
                "200000, 'youtube_music', 'video-id', :now, NULL, 'available')"
            ),
            {"id": asset_id, "sha": uuid.uuid4().hex, "now": now},
        )
        await connection.execute(
            text(
                "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
                "VALUES (:t, :a, true, 'auto', :now)"
            ),
            {"t": track_id, "a": asset_id, "now": now},
        )
    return job_id


async def _select(settings: Settings, expected: int):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            return await lock_retryable_failed_jobs(connection, expected=expected)
    finally:
        await engine.dispose()


async def _seed(settings: Settings, builder) -> dict:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            return await builder(connection)
    finally:
        await engine.dispose()


async def _seed_mixed(connection) -> dict:
    u1, u2 = await _user(connection, "1"), await _user(connection, "2")
    return {
        "ok_1": await _failed_job(connection, "1", u1),
        "ok_2": await _failed_job(connection, "2", u2, failure_class="rate_limited"),
        "not_found": await _failed_job(connection, "3", u1, failure_class="not_found"),
        "playable": await _failed_job(connection, "4", u2, available=True),
    }


async def test_selects_only_counted_retryable_jobs(test_db_env: Settings) -> None:
    seeded = await _seed(test_db_env, _seed_mixed)

    selection = await _select(test_db_env, expected=2)

    assert [job.id for job in selection.jobs] == sorted([seeded["ok_1"], seeded["ok_2"]])
    assert selection.requester_rows == 2
    assert {job.variant_key for job in selection.jobs} == {"v1", "v2"}


async def test_expected_mismatch_raises_count_changed_with_current_number(test_db_env: Settings) -> None:
    await _seed(test_db_env, _seed_mixed)

    with pytest.raises(RetryCountChangedError) as raised:
        await _select(test_db_env, expected=3)

    assert raised.value.retryable_failed == 2


async def test_empty_set_with_expected_zero_returns_empty_selection(test_db_env: Settings) -> None:
    selection = await _select(test_db_env, expected=0)

    assert selection.jobs == ()
    assert selection.requester_rows == 0


async def test_empty_set_with_positive_expected_raises_count_changed(test_db_env: Settings) -> None:
    with pytest.raises(RetryCountChangedError) as raised:
        await _select(test_db_env, expected=1)

    assert raised.value.retryable_failed == 0


async def test_over_the_cap_raises_too_many(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(test_db_env, _seed_mixed)
    monkeypatch.setattr(failed_jobs_selection, "MAX_RETRY_JOBS", 1)

    with pytest.raises(RetryTooManyError):
        await _select(test_db_env, expected=2)
