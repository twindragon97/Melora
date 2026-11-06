"""H4: la política ante un `failed` previo se evalúa antes que la convergencia.

ADR-0005 §3 numera el paso 4 (política `on_failed` ante un `failed` previo de
*este* usuario) antes que el paso 5 (convergencia). El agujero que esta
prueba cierra: a un usuario A le falló la variante; después, un usuario B
pide la misma variante y hay un job vivo (de B); A vuelve a pedirla con
`on_failed = skip`. Si el código consulta `find_previous_failure` solo
cuando no hay ningún job vivo -- el orden que tenía el código antes de este
arreglo --, A se adjunta en silencio al job vivo de B, que es exactamente el
reintento que su política decía evitar (ADR-0005 §3: *"Download all
reintentaría en silencio todo lo que falló, que es exactamente lo que el
owner prohíbe"*). Con el orden correcto, A recibe `PREVIOUS_FAILURE_SKIPPED`
apuntando a su propio job fallido, y no queda como solicitante del job de B.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import RequesterOrigin
from melora.acquisition.service import (
    AcquisitionService,
    EnsureOutcome,
    OnFailedPolicy,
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
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-politica-%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-politica-%'"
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

    Esta prueba ejerce el orden entre la política de `failed` y la
    convergencia (E4/E5), no E1: sin un `track_recording`, `ensure_playable`
    rechazaría la petición antes de llegar a la parte que aquí importa.
    Mismo patrón que `test_acquisition_convergence.py::_insert_track`.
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
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Politica', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-politica-{suffix}",
            "email": f"acq-politica-{suffix}@example.test",
        },
    )
    return user_id


async def test_skip_sobre_un_failed_propio_no_se_ignora_por_un_job_vivo_ajeno(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id, variant_key="v1")

            user_a = await _insert_user(test_db_env, suffix="a")
            user_b = await _insert_user(test_db_env, suffix="b")

            # El job terminal (fallido) de A: ya pasó, ya no bloquea el único
            # parcial de `(track_id, variant_key)` (sólo cubre no terminales).
            failed_job_id = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job "
                    "(id, track_id, variant_key, state, terminal_at, created_at, first_eligible_at) "
                    "VALUES (:id, :track_id, 'v1', 'failed', :now, :now, :now)"
                ),
                {"id": failed_job_id, "track_id": track_id, "now": datetime.now(timezone.utc)},
            )
            await connection.execute(
                text(
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                    "VALUES (:id, :job_id, :user_id, 'explicit_download', 'active')"
                ),
                {"id": uuid.uuid4(), "job_id": failed_job_id, "user_id": user_a},
            )

            # El job vivo de B para la misma variante: distinto usuario, nada
            # que ver con el `failed` de A.
            live_job_id = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job "
                    "(id, track_id, variant_key, state, created_at, first_eligible_at) "
                    "VALUES (:id, :track_id, 'v1', 'queued', :now, :now)"
                ),
                {"id": live_job_id, "track_id": track_id, "now": datetime.now(timezone.utc)},
            )
            await connection.execute(
                text(
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                    "VALUES (:id, :job_id, :user_id, 'explicit_download', 'active')"
                ),
                {"id": uuid.uuid4(), "job_id": live_job_id, "user_id": user_b},
            )
    finally:
        await owner_engine.dispose()

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        service = AcquisitionService(
            engine=engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
        )
        resultado = await service.ensure_playable(
            track_id=track_id,
            variant_key="v1",
            user_id=user_a,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
            on_failed=OnFailedPolicy.SKIP,
        )
    finally:
        await engine.dispose()

    assert resultado.outcome is EnsureOutcome.PREVIOUS_FAILURE_SKIPPED, resultado
    assert resultado.job_id == failed_job_id

    # A no puede haber quedado como solicitante del job vivo de B: su
    # política decía saltar el reintento, no adjuntarse a uno ajeno.
    filas_vivo = await _owner_rows(
        test_db_env,
        "SELECT user_id FROM job_requester WHERE job_id = :job_id",
        {"job_id": live_job_id},
    )
    assert {fila["user_id"] for fila in filas_vivo} == {user_b}, (
        "el job vivo tiene que seguir teniendo solo a B como solicitante, y "
        f"tiene {[fila['user_id'] for fila in filas_vivo]}"
    )
