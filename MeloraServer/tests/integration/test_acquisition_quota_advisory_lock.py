"""H1: el advisory lock por usuario (clave 5) hace que la cuota sea un límite real.

ADR-0005 §5.7: bajo `READ COMMITTED`, contar-comparar-insertar sin un lock
por usuario es una carrera -- dos peticiones **simultáneas del mismo
usuario** pueden contar, las dos, por debajo del límite antes de que
cualquiera escriba, y las dos pasan, superando el límite entre ambas. Esta
prueba ejerce justo esa carrera con `asyncio.gather` sobre dos conexiones
reales y separadas (mismo patrón que `test_acquisition_convergence.py`): si
el lock de `store.lock_active_request_quota` no sirviera, ambas peticiones
verían `active = 0` antes de que ninguna hubiera confirmado y las dos
pasarían la comprobación -- con el lock, la segunda espera a que la primera
confirme (o deshaga) y recuenta ya viendo la fila de la primera.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import RequesterOrigin
from melora.acquisition.service import (
    ActiveRequestQuotaExceededError,
    AcquisitionService,
    EnsureOutcome,
)
from melora.acquisition.settings import AcquisitionSettings
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)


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
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-cuota-%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-cuota-%'"
    )


async def _insert_artist(connection: AsyncConnection) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
            "VALUES (:id, 'Artist', 'artist', 1, :now)"
        ),
        {"id": artist_id, "now": datetime.now(timezone.utc)},
    )
    return artist_id


async def _insert_track(
    connection: AsyncConnection, artist_id: uuid.UUID, *, variant_key: str
) -> uuid.UUID:
    """Una pista con identidad **confirmada** (E1, ADR-0005 §3).

    Esta prueba ejerce la cuota (E2.5), no E1: sin un `track_recording`,
    `ensure_playable` rechazaría la petición antes de llegar a la parte que
    aquí importa. Mismo patrón que
    `test_acquisition_convergence.py::_insert_track`.
    """
    track_id = uuid.uuid4()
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
            "variant_key": variant_key,
            "now": datetime.now(timezone.utc),
        },
    )
    await connection.execute(
        text(
            "INSERT INTO track_recording (id, track_id, video_id, confidence) "
            "VALUES (:id, :track_id, :video_id, 'asserted')"
        ),
        {"id": uuid.uuid4(), "track_id": track_id, "video_id": f"video-{track_id}"},
    )
    return track_id


async def _insert_user(settings: Settings, *, suffix: str) -> uuid.UUID:
    """Mismo patrón que `test_acquisition_convergence.py::_insert_user`."""
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Cuota', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-cuota-{suffix}",
            "email": f"acq-cuota-{suffix}@example.test",
        },
    )
    return user_id


def _service_for_new_connection(
    settings: Settings, *, limit: int
) -> tuple[AcquisitionService, AsyncEngine]:
    """Un motor propio por llamador, igual que en `test_acquisition_convergence.py`:
    cada `ensure_playable` tiene que abrir su propia transacción física para
    que la carrera sea real y no una serialización oculta por compartir
    conexión.
    """
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    service = AcquisitionService(
        engine=engine, settings=AcquisitionSettings(max_active_requests_per_user=limit)
    )
    return service, engine


async def test_dos_peticiones_simultaneas_del_mismo_usuario_no_superan_la_cuota(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            # Dos pistas distintas: cada petición crea su propio job, así que
            # sin el lock por usuario nada más que la cuota impediría que
            # ambas pasaran a la vez.
            track_id_1 = await _insert_track(connection, artist_id, variant_key="v1")
            track_id_2 = await _insert_track(connection, artist_id, variant_key="v2")
    finally:
        await owner_engine.dispose()

    user_id = await _insert_user(test_db_env, suffix="u1")

    (servicio_1, motor_1) = _service_for_new_connection(test_db_env, limit=1)
    (servicio_2, motor_2) = _service_for_new_connection(test_db_env, limit=1)

    try:
        resultados = await asyncio.gather(
            servicio_1.ensure_playable(
                track_id=track_id_1,
                variant_key="v1",
                user_id=user_id,
                origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
            ),
            servicio_2.ensure_playable(
                track_id=track_id_2,
                variant_key="v2",
                user_id=user_id,
                origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
            ),
            return_exceptions=True,
        )
    finally:
        await motor_1.dispose()
        await motor_2.dispose()

    aceptados = [r for r in resultados if not isinstance(r, BaseException)]
    rechazados = [r for r in resultados if isinstance(r, BaseException)]

    assert len(aceptados) == 1, (
        "exactamente una de las dos peticiones simultáneas tiene que "
        f"admitirse con el límite en 1, y se admitieron {len(aceptados)}: "
        f"{resultados}"
    )
    assert aceptados[0].outcome is EnsureOutcome.ACCEPTED

    assert len(rechazados) == 1, (
        f"la otra tiene que rechazarse por cuota, y hubo {len(rechazados)}: "
        f"{resultados}"
    )
    assert isinstance(rechazados[0], ActiveRequestQuotaExceededError)
    assert rechazados[0].limit == 1
    assert rechazados[0].active == 1

    filas_activas = await _owner_rows(
        test_db_env,
        "SELECT user_id FROM job_requester WHERE user_id = :user_id AND state = 'active'",
        {"user_id": user_id},
    )
    assert len(filas_activas) == 1, (
        "la cuota tiene que quedar en 1 de verdad en la base de datos, no "
        f"solo en lo que devolvió la llamada que ganó, y hay {len(filas_activas)}"
    )
