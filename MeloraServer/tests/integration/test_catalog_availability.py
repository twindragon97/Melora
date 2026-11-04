"""Derivación de `track.availability` contra PostgreSQL real (ADR-0001 §7, M6 §3.1).

Se prueba insertando `audio_asset`/`track_asset` de verdad en los tres
estados y comprobando los tres resultados: es la comprobación explícita que
m6-catalog.md §2.3 exige para que esta derivación no sea "devolver
`metadata_only` fijo con una consulta de adorno alrededor".
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.availability import TrackAvailability, load_track_availability
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings


async def _truncate_catalog_tables(settings: Settings) -> None:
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


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings):
    await apply_migrations()
    await _truncate_catalog_tables(test_db_env)
    yield
    await _truncate_catalog_tables(test_db_env)


async def _insert_artist(connection: AsyncConnection) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, 'Artist', 'artist', NULL, 1, :now)"
        ),
        {"id": artist_id, "now": datetime.now(timezone.utc)},
    )
    return artist_id


async def _insert_track(connection: AsyncConnection, artist_id: uuid.UUID) -> uuid.UUID:
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, 'Track', 'track', :artist_id, 200000, NULL, 'original', "
            "'explicit', '', NULL, true, :variant_key, 1, NULL, :now)"
        ),
        {
            "id": track_id,
            "artist_id": artist_id,
            "variant_key": uuid.uuid4().hex,
            "now": datetime.now(timezone.utc),
        },
    )
    return track_id


async def _insert_asset(connection: AsyncConnection, *, state: str) -> uuid.UUID:
    asset_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, "
            "container, codec, bitrate_bps, sample_rate_hz, channels, "
            "duration_ms_measured, source_kind, source_ref, acquired_at, "
            "acquired_by_source_id, state) "
            "VALUES (:id, :sha256, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, "
            "200000, 'youtube_music', 'video-id', :now, NULL, :state)"
        ),
        {
            "id": asset_id,
            "sha256": uuid.uuid4().hex,
            "now": datetime.now(timezone.utc),
            "state": state,
        },
    )
    return asset_id


async def _bind_asset(
    connection: AsyncConnection, track_id: uuid.UUID, asset_id: uuid.UUID
) -> None:
    await connection.execute(
        text(
            "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
            "VALUES (:track_id, :asset_id, true, 'auto', :now)"
        ),
        {"track_id": track_id, "asset_id": asset_id, "now": datetime.now(timezone.utc)},
    )


async def test_sin_ningun_asset_es_metadata_only(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                track_id = await _insert_track(connection, artist_id)

            result = await load_track_availability(connection, [track_id])
    finally:
        await engine.dispose()

    assert result == {track_id: TrackAvailability.METADATA_ONLY}


async def test_con_un_asset_available_es_available(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                track_id = await _insert_track(connection, artist_id)
                asset_id = await _insert_asset(connection, state="available")
                await _bind_asset(connection, track_id, asset_id)

            result = await load_track_availability(connection, [track_id])
    finally:
        await engine.dispose()

    assert result == {track_id: TrackAvailability.AVAILABLE}


@pytest.mark.parametrize("state", ["missing", "quarantined"])
async def test_con_un_asset_missing_o_quarantined_es_unavailable(
    test_db_env: Settings, state: str
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                track_id = await _insert_track(connection, artist_id)
                asset_id = await _insert_asset(connection, state=state)
                await _bind_asset(connection, track_id, asset_id)

            result = await load_track_availability(connection, [track_id])
    finally:
        await engine.dispose()

    assert result == {track_id: TrackAvailability.UNAVAILABLE}


async def test_un_asset_available_domina_sobre_otro_missing_de_la_misma_pista(
    test_db_env: Settings,
) -> None:
    """Si **algún** asset enlazado está disponible, la pista está disponible,
    aunque otro asset viejo de la misma pista esté `missing`.
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                track_id = await _insert_track(connection, artist_id)
                asset_missing = await _insert_asset(connection, state="missing")
                asset_available = await _insert_asset(connection, state="available")
                await _bind_asset(connection, track_id, asset_missing)
                await _bind_asset(connection, track_id, asset_available)

            result = await load_track_availability(connection, [track_id])
    finally:
        await engine.dispose()

    assert result == {track_id: TrackAvailability.AVAILABLE}


async def test_downloading_y_validating_no_cuentan_como_available_ni_unavailable(
    test_db_env: Settings,
) -> None:
    """D-83: el estado interno de adquisición en vuelo nunca se proyecta
    aquí. Una pista con un asset `downloading` y nada más sigue siendo
    `metadata_only` para la disponibilidad compartida.
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                track_id = await _insert_track(connection, artist_id)
                asset_id = await _insert_asset(connection, state="downloading")
                await _bind_asset(connection, track_id, asset_id)

            result = await load_track_availability(connection, [track_id])
    finally:
        await engine.dispose()

    assert result == {track_id: TrackAvailability.METADATA_ONLY}


async def test_lote_de_varias_pistas_en_una_sola_consulta(test_db_env: Settings) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                artist_id = await _insert_artist(connection)
                metadata_only_track = await _insert_track(connection, artist_id)
                available_track = await _insert_track(connection, artist_id)
                asset_id = await _insert_asset(connection, state="available")
                await _bind_asset(connection, available_track, asset_id)

            result = await load_track_availability(
                connection, [metadata_only_track, available_track]
            )
    finally:
        await engine.dispose()

    assert result == {
        metadata_only_track: TrackAvailability.METADATA_ONLY,
        available_track: TrackAvailability.AVAILABLE,
    }
