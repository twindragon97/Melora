"""`find_reusable_artist` (M7 S17) contra PostgreSQL real: gana el `id` menor."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.materialization import find_reusable_artist
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

_LOW_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")
_HIGH_ID = uuid.UUID("ffffffff-0000-4000-8000-000000000001")


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    await apply_migrations()
    await _truncate(test_db_env)
    yield
    await _truncate(test_db_env)


async def _truncate(settings: Settings) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "TRUNCATE playlist_item, playlist, track_like, saved_album, followed_artist, followed_external_artist, saved_external_album, listen, job_event, job_attempt, job_requester, acquisition_job, "
                        "match_candidate, match_resolution, demo_catalog_row, "
                        "track_recording, track_asset, audio_asset, "
                        "track_artist, artist_provider_ref, album_track, track, album, artist"
                    )
                )
    finally:
        await engine.dispose()


async def _insert_artist(
    connection: AsyncConnection, artist_id: uuid.UUID, name_normalized: str, version: int = 1
) -> None:
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, :name, :name_normalized, NULL, :version, :created_at)"
        ),
        {
            "id": artist_id,
            "name": name_normalized,
            "name_normalized": name_normalized,
            "version": version,
            "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
        },
    )


async def test_two_namesakes_resolve_to_the_lowest_id(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                # El de id mayor se inserta primero: el orden físico no decide.
                await _insert_artist(connection, _HIGH_ID, "the weeknd")
                await _insert_artist(connection, _LOW_ID, "the weeknd")
                await _insert_artist(connection, uuid.uuid4(), "otro artista")
                assert await find_reusable_artist(connection, "the weeknd", 1) == _LOW_ID
    finally:
        await engine.dispose()


async def test_no_match_returns_none_and_version_is_part_of_the_key(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await _insert_artist(connection, _LOW_ID, "the weeknd", version=1)
                assert await find_reusable_artist(connection, "desconocido", 1) is None
                assert await find_reusable_artist(connection, "the weeknd", 2) is None
    finally:
        await engine.dispose()
