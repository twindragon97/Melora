"""Álbum opcional y desempate de `load_local_track_metadata` (S14, ADR-0020 §1.1)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.interfaces.http.local_track_metadata import load_local_track_metadata
from melora.platform.config import Settings

_NOW = datetime.now(timezone.utc)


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
                        "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
                        "match_candidate, match_resolution, demo_catalog_row, "
                        "track_recording, track_asset, audio_asset, "
                        "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
                    )
                )
    finally:
        await engine.dispose()


async def _album(
    connection: AsyncConnection,
    artist_id: uuid.UUID,
    title: str,
    release_date: date | None,
    album_id: uuid.UUID | None = None,
) -> uuid.UUID:
    album_id = album_id or uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, created_at) "
            "VALUES (:id, :t, :t, :a, :rd, 'album', 'standard', NULL, 1, :now)"
        ),
        {"id": album_id, "t": title, "a": artist_id, "rd": release_date, "now": _NOW},
    )
    return album_id


async def test_sin_album_track_sale_con_album_nulo_y_el_desempate_se_conserva(
    test_db_env: Settings,
) -> None:
    artist_id, suelta, en_dos, mismo_dia = (uuid.uuid4() for _ in range(4))
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "INSERT INTO artist (id, name, name_normalized, disambiguation, "
                        "normalizer_version, created_at) VALUES (:id, 'a', 'a', NULL, 1, :now)"
                    ),
                    {"id": artist_id, "now": _NOW},
                )
                for track_id in (suelta, en_dos, mismo_dia):
                    await connection.execute(
                        text(
                            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
                            "duration_ms_canonical, isrc, version_type, explicitness, "
                            "version_label, remaster_year, is_official_audio, variant_key, "
                            "normalizer_version, merged_into_id, created_at) "
                            "VALUES (:id, 't', 't', :a, 200000, NULL, 'original', 'explicit', "
                            "'', NULL, true, :vk, 1, NULL, :now)"
                        ),
                        {"id": track_id, "a": artist_id, "vk": uuid.uuid4().hex, "now": _NOW},
                    )
                antiguo = await _album(connection, artist_id, "Original", date(1990, 1, 1))
                reciente = await _album(connection, artist_id, "Recopilatorio", date(2005, 1, 1))
                sin_fecha = await _album(connection, artist_id, "Sin fecha", None)
                id_bajo = await _album(
                    connection, artist_id, "Gemelo A", date(2000, 1, 1),
                    uuid.UUID(int=1),
                )
                id_alto = await _album(
                    connection, artist_id, "Gemelo B", date(2000, 1, 1),
                    uuid.UUID(int=2),
                )
                for album_id in (reciente, sin_fecha, antiguo):
                    await _link(connection, album_id, en_dos)
                for album_id in (id_alto, id_bajo):
                    await _link(connection, album_id, mismo_dia)
    finally:
        await engine.dispose()

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            metadata = await load_local_track_metadata(connection, [suelta, en_dos, mismo_dia])
    finally:
        await engine.dispose()

    assert metadata[suelta].album_id is None
    assert metadata[suelta].album_title is None
    assert metadata[en_dos].album_title == "Original"
    assert metadata[mismo_dia].album_id == uuid.UUID(int=1)


async def _link(connection: AsyncConnection, album_id: uuid.UUID, track_id: uuid.UUID) -> None:
    await connection.execute(
        text(
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
            "VALUES (:al, :t, 1, 1)"
        ),
        {"al": album_id, "t": track_id},
    )
