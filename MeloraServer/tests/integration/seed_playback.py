"""Sembrado compartido por las pruebas de integración de reproducción (M17 P4).

Inserta con el rol `melora_owner` porque `melora_app` solo tiene `SELECT` sobre
medios y catálogo. Cada pista y cada asset recibe identificadores propios, así
que las pruebas pueden sembrar varios sin chocar con `content_sha256 UNIQUE`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.config import Settings

TABLAS_DE_CATALOGO = (
    "lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, musicbrainz_lookup, album_provider_ref, album_track, track, album, artist"
)


def motor_propietario(settings: Settings) -> AsyncEngine:
    return create_async_engine(settings.owner_database_url, poolclass=NullPool)


async def vaciar_catalogo(settings: Settings) -> None:
    engine = motor_propietario(settings)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text(f"TRUNCATE {TABLAS_DE_CATALOGO}"))
    finally:
        await engine.dispose()


async def insertar_pista(connection: AsyncConnection) -> uuid.UUID:
    """Un artista nuevo y una pista suya; devuelve el id de la pista."""
    ahora = datetime.now(timezone.utc)
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, 'Artista', 'artista', NULL, 1, :now)"
        ),
        {"id": artist_id, "now": ahora},
    )
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, 'Pista', 'pista', :artist_id, 200000, NULL, 'original', "
            "'explicit', '', NULL, true, :variant_key, 1, NULL, :now)"
        ),
        {
            "id": track_id,
            "artist_id": artist_id,
            "variant_key": uuid.uuid4().hex,
            "now": ahora,
        },
    )
    return track_id


async def insertar_asset(
    connection: AsyncConnection,
    *,
    state: str = "available",
    asset_id: uuid.UUID | None = None,
    storage_ref: str = "ref",
    byte_size: int = 1000,
    container: str = "m4a",
    content_sha256: str | None = None,
    duration_ms: int = 200000,
) -> uuid.UUID:
    asset_id = asset_id or uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, "
            "container, codec, bitrate_bps, sample_rate_hz, channels, "
            "duration_ms_measured, source_kind, source_ref, acquired_at, "
            "acquired_by_source_id, state) "
            "VALUES (:id, :sha256, :storage_ref, :byte_size, :container, 'aac', "
            "128000, 44100, 2, :duration_ms, 'youtube_music', 'video-id', :now, "
            "NULL, :state)"
        ),
        {
            "id": asset_id,
            "sha256": content_sha256 or uuid.uuid4().hex,
            "storage_ref": storage_ref,
            "byte_size": byte_size,
            "container": container,
            "duration_ms": duration_ms,
            "now": datetime.now(timezone.utc),
            "state": state,
        },
    )
    return asset_id


async def enlazar(
    connection: AsyncConnection,
    track_id: uuid.UUID,
    asset_id: uuid.UUID,
    *,
    is_primary: bool,
    bound_at: datetime,
) -> None:
    await connection.execute(
        text(
            "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
            "VALUES (:track_id, :asset_id, :is_primary, 'auto', :bound_at)"
        ),
        {
            "track_id": track_id,
            "asset_id": asset_id,
            "is_primary": is_primary,
            "bound_at": bound_at,
        },
    )
