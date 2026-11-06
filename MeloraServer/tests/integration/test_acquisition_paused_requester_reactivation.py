"""H5: un solicitante `paused` que vuelve a pedir queda reactivado a `active`.

`ensure_playable` distingue `active` de `paused` al comprobar si este usuario
ya es solicitante vivo del job (`service.py`, rama `live_requester_state`):
`active` toma el atajo de idempotencia y no escribe nada; `paused` queda
**fuera** a propósito porque no es la misma petición repetida, es una
reanudación, y tiene que atravesar la cuota y llegar a `attach_requester`
-- que es quien sabe reactivar (`DO UPDATE SET state = 'active'`).

Medido por el encargo: revirtiendo ese arreglo -- tratando `paused` igual que
`active` en el atajo, es decir devolviendo sin escribir -- las 34 pruebas de
acquisition existentes seguían en verde. Nada en producción escribe todavía
`paused` (la pausa es M15/M24c), así que esta prueba siembra la fila a mano,
mismo patrón que `test_acquisition_failed_policy_before_convergence.py`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import RequesterOrigin
from melora.acquisition.service import AcquisitionService, EnsureOutcome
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
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-pausada-%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-pausada-%'"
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
    """Una pista con identidad **confirmada** (E1, ADR-0005 §3): sin
    `track_recording`, `ensure_playable` rechazaría la petición antes de
    llegar al atajo de `live_requester_state` que esta prueba ejerce. Mismo
    patrón que `test_acquisition_convergence.py::_insert_track`.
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
        "VALUES (:id, :username, :email, 'Pausada', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-pausada-{suffix}",
            "email": f"acq-pausada-{suffix}@example.test",
        },
    )
    return user_id


async def _requester_state(
    test_db_env: Settings, *, job_id: uuid.UUID, user_id: uuid.UUID
) -> str | None:
    rows = await _owner_rows(
        test_db_env,
        "SELECT state FROM job_requester WHERE job_id = :job_id AND user_id = :user_id",
        {"job_id": job_id, "user_id": user_id},
    )
    return None if not rows else rows[0]["state"]


async def test_solicitante_pausado_que_vuelve_a_pedir_queda_reactivado_a_active(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id, variant_key="v1")
            user_id = await _insert_user(test_db_env, suffix="reanuda")

            # El job vivo (no terminal) para esta variante, con el
            # solicitante ya `paused` -- sembrado a mano porque nada en
            # producción escribe todavía ese estado (M15/M24c).
            job_id = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job "
                    "(id, track_id, variant_key, state, created_at, first_eligible_at) "
                    "VALUES (:id, :track_id, 'v1', 'queued', :now, :now)"
                ),
                {"id": job_id, "track_id": track_id, "now": datetime.now(timezone.utc)},
            )
            await connection.execute(
                text(
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                    "VALUES (:id, :job_id, :user_id, 'explicit_download', 'paused')"
                ),
                {"id": uuid.uuid4(), "job_id": job_id, "user_id": user_id},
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
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
    finally:
        await engine.dispose()

    # Si el atajo tratara `paused` igual que `active` (la mutación medida por
    # el encargo), se devolvería `ACCEPTED`/`created=False` sin escribir
    # nada, y el `assert` de más abajo sobre el estado en la base -- no este
    # -- es el que rompería. Se deja también este `assert` sobre el
    # resultado porque es lo primero que vería quien lea el fallo.
    assert resultado.outcome is EnsureOutcome.ACCEPTED, resultado
    assert resultado.job_id == job_id, (
        "la reanudación converge en el mismo job vivo, no crea uno nuevo"
    )
    assert resultado.created is False

    # El `assert` que de verdad distingue "reanudar" de "atajo mudo": con el
    # atajo roto (tratando `paused` como ya vivo y devolviendo sin tocar la
    # base), esta fila seguiría en `paused` y este `assert` rompería aunque
    # el de arriba sobre `resultado.outcome` ya hubiera pasado.
    assert await _requester_state(test_db_env, job_id=job_id, user_id=user_id) == "active", (
        "un solicitante paused que repite la peticion tiene que quedar "
        "reactivado a active, no seguir pausado"
    )
