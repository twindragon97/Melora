"""M14 S3-IT: `BulkDownloadService` contra PostgreSQL real (m14 §3.1, §3.3, §7).

Cubre lo que las pruebas unitarias no pueden: el índice único parcial del lote
activo (I12), la regla de origen al cancelar (I13), el asentado en línea (D-217),
la cuota, el enmascarado entre usuarios y la cancelación suelta de un job.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.bulk_service import (
    BulkDownloadService,
    BulkNotFoundError,
    CreateBulkOutcome,
)
from melora.acquisition.models import BulkSourceKind, RequesterOrigin
from melora.acquisition.service import AcquisitionService, WithdrawOutcome
from melora.acquisition.settings import AcquisitionSettings
from melora.catalog.queries import CatalogStore
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)
_USER_PATTERN = "DELETE FROM app_user WHERE username LIKE 'bulk-it-%'"


async def _owner_execute(settings: Settings, sql: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _owner_rows(settings: Settings, sql: str, params: dict | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(sql), params or {})
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, _USER_PATTERN)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, _USER_PATTERN)


async def _insert_user(settings: Settings, suffix: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Bulk', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"bulk-it-{suffix}",
            "email": f"bulk-it-{suffix}@example.test",
        },
    )
    return user_id


async def _insert_tracks(settings: Settings, count: int, *, available: int = 0) -> list[uuid.UUID]:
    """`count` pistas con identidad confirmada; las `available` primeras ya
    tienen audio en la pool.
    """
    now = datetime.now(timezone.utc)
    artist_id = uuid.uuid4()
    track_ids: list[uuid.UUID] = []
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:id, 'Artist', 'artist', 1, :now)"
                ),
                {"id": artist_id, "now": now},
            )
            for index in range(count):
                track_id = uuid.uuid4()
                track_ids.append(track_id)
                await connection.execute(
                    text(
                        "INSERT INTO track "
                        "(id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
                        " version_type, explicitness, version_label, is_official_audio, "
                        " variant_key, normalizer_version, created_at) "
                        "VALUES (:id, 'T', 't', :artist_id, 200000, 'original', 'explicit', '', "
                        " true, :variant_key, 1, :now)"
                    ),
                    {
                        "id": track_id,
                        "artist_id": artist_id,
                        "variant_key": f"v{index}",
                        "now": now,
                    },
                )
                await connection.execute(
                    text(
                        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                        "VALUES (:id, :track_id, :video_id, 'asserted')"
                    ),
                    {"id": uuid.uuid4(), "track_id": track_id, "video_id": f"video-{track_id}"},
                )
                if index < available:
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
    finally:
        await engine.dispose()
    return track_ids


async def _insert_playlist(
    settings: Settings, user_id: uuid.UUID, track_ids: list[uuid.UUID]
) -> uuid.UUID:
    playlist_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO playlist (id, user_id, name) VALUES (:id, :user_id, 'P')",
        {"id": playlist_id, "user_id": user_id},
    )
    for position, track_id in enumerate(track_ids):
        await _add_to_playlist(settings, playlist_id, track_id, position)
    return playlist_id


async def _add_to_playlist(
    settings: Settings, playlist_id: uuid.UUID, track_id: uuid.UUID, position: int
) -> None:
    await _owner_execute(
        settings,
        "INSERT INTO playlist_item (id, playlist_id, track_id, position) "
        "VALUES (:id, :playlist_id, :track_id, :position)",
        {
            "id": uuid.uuid4(),
            "playlist_id": playlist_id,
            "track_id": track_id,
            "position": position,
        },
    )


async def _like(settings: Settings, user_id: uuid.UUID, track_ids: list[uuid.UUID]) -> None:
    for track_id in track_ids:
        await _owner_execute(
            settings,
            "INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:u, :t, now())",
            {"u": user_id, "t": track_id},
        )


class _Services:
    """Un motor `NullPool` por servicio: cada llamada obtiene su propia conexión
    física, que es lo que hace real la carrera.
    """

    def __init__(self, settings: Settings, *, quota: int | None = None) -> None:
        self._settings = settings
        self._quota = quota
        self._engines: list = []

    def make(self) -> tuple[BulkDownloadService, AcquisitionService]:
        engine = create_async_engine(self._settings.app_database_url, poolclass=NullPool)
        self._engines.append(engine)
        acquisition = AcquisitionService(
            engine=engine,
            settings=AcquisitionSettings(max_active_requests_per_user=self._quota),
        )
        bulk = BulkDownloadService(
            engine=engine,
            acquisition=acquisition,
            catalog=CatalogStore(engine),
            search_result_daily_cap=100,
        )
        return bulk, acquisition

    async def dispose(self) -> None:
        for engine in self._engines:
            await engine.dispose()


@pytest.fixture
async def services(test_db_env: Settings):
    holder = _Services(test_db_env)
    yield holder
    await holder.dispose()


async def _requesters(settings: Settings, user_id: uuid.UUID) -> list[dict]:
    return await _owner_rows(
        settings,
        "SELECT job_id, origin, state FROM job_requester WHERE user_id = :u",
        {"u": user_id},
    )


async def _items(settings: Settings, bulk_id: uuid.UUID) -> list[dict]:
    return await _owner_rows(
        settings,
        "SELECT track_id, job_id, state, deferred_reason FROM bulk_download_item "
        "WHERE bulk_id = :b ORDER BY position",
        {"b": bulk_id},
    )


async def test_i12_cinco_create_bulk_concurrentes_dejan_un_solo_lote(
    test_db_env: Settings, services: _Services
) -> None:
    user = await _insert_user(test_db_env, "i12")
    tracks = await _insert_tracks(test_db_env, 3)
    playlist = await _insert_playlist(test_db_env, user, tracks)

    async def call():
        bulk, _ = services.make()
        return await bulk.create_bulk(
            user_id=user,
            session_id=None,
            source_kind=BulkSourceKind.PLAYLIST,
            source_ref=str(playlist),
        )

    results = await asyncio.gather(*(call() for _ in range(5)))

    outcomes = sorted(result.outcome.value for result in results)
    assert outcomes == ["created"] + ["joined"] * 4, outcomes

    lotes = await _owner_rows(
        test_db_env, "SELECT id, state FROM bulk_download_request WHERE user_id = :u", {"u": user}
    )
    assert len(lotes) == 1 and lotes[0]["state"] == "active", lotes
    items = await _items(test_db_env, lotes[0]["id"])
    assert len(items) == 3
    assert {item["track_id"] for item in items} == set(tracks)
    requesters = await _requesters(test_db_env, user)
    assert len(requesters) == 3
    assert len({row["job_id"] for row in requesters}) == 3
    jobs = await _owner_rows(test_db_env, "SELECT track_id FROM acquisition_job")
    assert len(jobs) == 3, jobs


async def test_i13_pista_en_dos_listas_el_solicitante_sobrevive_al_primer_cancelar(
    test_db_env: Settings, services: _Services
) -> None:
    user = await _insert_user(test_db_env, "i13")
    (track,) = await _insert_tracks(test_db_env, 1)
    playlist = await _insert_playlist(test_db_env, user, [track])
    await _like(test_db_env, user, [track])
    bulk, _ = services.make()

    batch_a = await bulk.create_bulk(
        user_id=user, session_id=None, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
    )
    batch_b = await bulk.create_bulk(
        user_id=user, session_id=None, source_kind=BulkSourceKind.LIKED, source_ref="liked"
    )
    assert batch_a.outcome is CreateBulkOutcome.CREATED
    assert batch_b.outcome is CreateBulkOutcome.CREATED
    assert batch_a.bulk is not None and batch_b.bulk is not None

    requesters = await _requesters(test_db_env, user)
    assert len(requesters) == 1 and requesters[0]["state"] == "active"
    jobs = await _owner_rows(test_db_env, "SELECT id FROM acquisition_job")
    assert len(jobs) == 1
    item_a = await _items(test_db_env, batch_a.bulk.id)
    item_b = await _items(test_db_env, batch_b.bulk.id)
    assert item_a[0]["job_id"] == item_b[0]["job_id"] == jobs[0]["id"]

    await bulk.cancel_bulk(user_id=user, bulk_id=batch_a.bulk.id)
    assert (await _requesters(test_db_env, user))[0]["state"] == "active"
    assert (await _items(test_db_env, batch_a.bulk.id))[0]["state"] == "cancelled"
    assert (await _items(test_db_env, batch_b.bulk.id))[0]["state"] == "active"

    await bulk.cancel_bulk(user_id=user, bulk_id=batch_b.bulk.id)
    assert (await _requesters(test_db_env, user))[0]["state"] == "cancelled"


async def test_i13_un_solicitante_de_descarga_explicita_no_lo_cancela_el_lote(
    test_db_env: Settings, services: _Services
) -> None:
    user = await _insert_user(test_db_env, "i13b")
    (track,) = await _insert_tracks(test_db_env, 1)
    playlist = await _insert_playlist(test_db_env, user, [track])
    bulk, acquisition = services.make()

    await acquisition.ensure_playable(
        track_id=track,
        variant_key="v0",
        user_id=user,
        origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
    )
    created = await bulk.create_bulk(
        user_id=user, session_id=None, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
    )
    assert created.bulk is not None
    requesters = await _requesters(test_db_env, user)
    assert len(requesters) == 1 and requesters[0]["origin"] == "explicit_download"

    await bulk.cancel_bulk(user_id=user, bulk_id=created.bulk.id)

    after = await _requesters(test_db_env, user)
    assert after[0]["state"] == "active", after
    jobs = await _owner_rows(test_db_env, "SELECT state FROM acquisition_job")
    assert jobs[0]["state"] not in ("cancelled", "failed", "available"), jobs


async def test_d217_unirse_en_curso_no_anade_pistas_nuevas(
    test_db_env: Settings, services: _Services
) -> None:
    user = await _insert_user(test_db_env, "d217a")
    tracks = await _insert_tracks(test_db_env, 3)
    playlist = await _insert_playlist(test_db_env, user, tracks[:2])
    bulk, _ = services.make()

    first = await bulk.create_bulk(
        user_id=user, session_id=None, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
    )
    await _add_to_playlist(test_db_env, playlist, tracks[2], 2)
    second = await bulk.create_bulk(
        user_id=user, session_id=None, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
    )

    assert first.outcome is CreateBulkOutcome.CREATED and first.bulk is not None
    assert second.outcome is CreateBulkOutcome.JOINED and second.bulk is not None
    assert second.bulk.id == first.bulk.id
    items = await _items(test_db_env, first.bulk.id)
    assert {item["track_id"] for item in items} == set(tracks[:2])


async def test_d217_con_todos_los_items_terminales_el_lote_viejo_se_asienta_en_linea(
    test_db_env: Settings, services: _Services
) -> None:
    user = await _insert_user(test_db_env, "d217b")
    tracks = await _insert_tracks(test_db_env, 2)
    playlist = await _insert_playlist(test_db_env, user, tracks)
    bulk, _ = services.make()

    first = await bulk.create_bulk(
        user_id=user, session_id=None, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
    )
    assert first.bulk is not None
    await _owner_execute(test_db_env, "UPDATE acquisition_job SET state = 'cancelled'")

    second = await bulk.create_bulk(
        user_id=user, session_id=None, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
    )

    assert second.outcome is CreateBulkOutcome.CREATED, second
    assert second.bulk is not None and second.bulk.id != first.bulk.id
    estados = {
        row["id"]: row["state"]
        for row in await _owner_rows(
            test_db_env, "SELECT id, state FROM bulk_download_request WHERE user_id = :u", {"u": user}
        )
    }
    assert estados[first.bulk.id] == "finished"
    assert estados[second.bulk.id] == "active"


async def test_cuota_de_dos_con_lote_de_cuatro_difiere_la_mitad_sin_excepcion(
    test_db_env: Settings,
) -> None:
    holder = _Services(test_db_env, quota=2)
    try:
        user = await _insert_user(test_db_env, "cuota")
        tracks = await _insert_tracks(test_db_env, 4)
        playlist = await _insert_playlist(test_db_env, user, tracks)
        bulk, _ = holder.make()

        result = await bulk.create_bulk(
            user_id=user,
            session_id=None,
            source_kind=BulkSourceKind.PLAYLIST,
            source_ref=str(playlist),
        )
    finally:
        await holder.dispose()

    assert result.bulk is not None
    items = await _items(test_db_env, result.bulk.id)
    assert [item["state"] for item in items].count("active") == 2
    deferred = [item for item in items if item["state"] == "deferred"]
    assert len(deferred) == 2
    assert all(item["deferred_reason"] == "quota" for item in deferred)
    assert result.counts.active == 2 and result.counts.deferred == 2


async def test_otro_usuario_no_puede_cancelar_el_lote_y_recibe_not_found(
    test_db_env: Settings, services: _Services
) -> None:
    user_a = await _insert_user(test_db_env, "mask-a")
    user_b = await _insert_user(test_db_env, "mask-b")
    tracks = await _insert_tracks(test_db_env, 2)
    playlist = await _insert_playlist(test_db_env, user_a, tracks)
    bulk, _ = services.make()
    created = await bulk.create_bulk(
        user_id=user_a,
        session_id=None,
        source_kind=BulkSourceKind.PLAYLIST,
        source_ref=str(playlist),
    )
    assert created.bulk is not None

    with pytest.raises(BulkNotFoundError):
        await bulk.cancel_bulk(user_id=user_b, bulk_id=created.bulk.id)

    rows = await _owner_rows(
        test_db_env, "SELECT state FROM bulk_download_request WHERE id = :b", {"b": created.bulk.id}
    )
    assert rows[0]["state"] == "active"
    assert {item["state"] for item in await _items(test_db_env, created.bulk.id)} == {"active"}
    assert all(row["state"] == "active" for row in await _requesters(test_db_env, user_a))


async def test_nothing_missing_no_deja_fila_de_lote(
    test_db_env: Settings, services: _Services
) -> None:
    user = await _insert_user(test_db_env, "nada")
    tracks = await _insert_tracks(test_db_env, 3, available=3)
    playlist = await _insert_playlist(test_db_env, user, tracks)
    bulk, _ = services.make()

    result = await bulk.create_bulk(
        user_id=user, session_id=None, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
    )

    assert result.outcome is CreateBulkOutcome.NOTHING_MISSING
    assert result.bulk is None
    assert result.counts.available == 3
    assert await _owner_rows(test_db_env, "SELECT 1 FROM bulk_download_request") == []
    assert await _owner_rows(test_db_env, "SELECT 1 FROM bulk_download_item") == []


async def test_cancelar_un_job_suelto_cancela_el_item_del_lote(
    test_db_env: Settings, services: _Services
) -> None:
    user = await _insert_user(test_db_env, "suelto")
    tracks = await _insert_tracks(test_db_env, 2)
    playlist = await _insert_playlist(test_db_env, user, tracks)
    bulk, acquisition = services.make()
    created = await bulk.create_bulk(
        user_id=user, session_id=None, source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist)
    )
    assert created.bulk is not None
    items = await _items(test_db_env, created.bulk.id)

    outcome = await acquisition.withdraw_request(job_id=items[0]["job_id"], user_id=user)

    assert outcome is WithdrawOutcome.WITHDRAWN
    after = await _items(test_db_env, created.bulk.id)
    assert after[0]["state"] == "cancelled"
    assert after[1]["state"] == "active"


async def test_el_indice_unico_parcial_impide_dos_lotes_activos_de_la_misma_lista(
    test_db_env: Settings,
) -> None:
    """La clave 5 ya serializa a `create_bulk`; esta prueba comprueba que el
    **índice** (D-217, I12) sostiene la invariante por sí solo.
    """
    from sqlalchemy.exc import IntegrityError

    user = await _insert_user(test_db_env, "indice")
    sql = (
        "INSERT INTO bulk_download_request "
        "(id, user_id, source_kind, source_ref, state, item_count) "
        "VALUES (:id, :u, 'liked', 'liked', :state, 1)"
    )
    await _owner_execute(test_db_env, sql, {"id": uuid.uuid4(), "u": user, "state": "active"})
    with pytest.raises(IntegrityError):
        await _owner_execute(test_db_env, sql, {"id": uuid.uuid4(), "u": user, "state": "active"})
    # Uno terminado de la misma lista sí cabe.
    await _owner_execute(test_db_env, sql, {"id": uuid.uuid4(), "u": user, "state": "finished"})
