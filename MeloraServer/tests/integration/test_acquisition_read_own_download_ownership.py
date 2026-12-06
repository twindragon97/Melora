"""El enmascaramiento de `store.read_own_download`, con filas reales en `melora_ci`.

`read_own_download(connection, *, job_id, user_id)` exige `user_id` en la
firma (no tiene valor por defecto) precisamente para que la comprobación de
pertenencia no dependa de que quien llama se acuerde de hacerla aparte. Pero
la firma obligatoria no demuestra que el `JOIN ... WHERE jr.user_id = :user_id
AND jr.state IN ('active', 'paused')` haga de verdad el filtro: medido por el
encargo, cambiando ese `WHERE` a `(jr.user_id = :user_id OR true)` -- es
decir, dejando que cualquiera lea el job de otro -- las 41 pruebas de
acquisition existentes seguían en verde. Esta prueba es la que falta para que
esa mutación concreta se vuelva roja.

Tres casos, los tres necesarios juntos (ninguno por separado lo demuestra):

1. B, sin relación con el job de A, pide su estado -> `None`. Es el caso que
   de verdad importa (privacidad), pero por sí solo no basta: una función que
   devolviera `None` *siempre*, sin mirar `user_id`, también lo pasaría.
2. La contraprueba: A, el dueño real, pide el mismo `job_id` -> sí obtiene el
   snapshot. Sin este caso, el de arriba se cumpliría con un `WHERE` roto que
   bloqueara a todo el mundo, A incluido.
3. Un `job_id` que no existe -> también `None`, igual que el caso 1: fija que
   "no es mío" y "no existe" son indistinguibles por construcción, que es
   exactamente lo que se exige (no se puede usar la respuesta para adivinar
   si el job existe).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.service import AcquisitionService
from melora.acquisition.settings import AcquisitionSettings
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

#: Mismas tablas que el resto de `test_acquisition_*`: la cola de admisión
#: depende del catálogo y hay que dejarlo limpio para la próxima prueba.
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


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-pertenencia-%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-pertenencia-%'"
    )


def _service(test_db_env: Settings) -> AcquisitionService:
    return AcquisitionService(
        engine=create_async_engine(test_db_env.app_database_url, poolclass=NullPool),
        settings=AcquisitionSettings(max_active_requests_per_user=None),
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


async def _insert_track(connection: AsyncConnection, artist_id: uuid.UUID) -> uuid.UUID:
    """Solo hace falta como clave ajena de `acquisition_job.track_id`.

    Esta prueba ejerce la pertenencia de `read_own_download`, no la identidad: no hace
    falta `track_recording` (mismo criterio que
    `test_acquisition_withdraw_sql.py::_insert_track`, que tampoco lo sembraba
    para probar `withdraw_request`).
    """
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track "
            "(id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
            " version_type, explicitness, version_label, is_official_audio, "
            " variant_key, normalizer_version, created_at) "
            "VALUES (:id, 'T', 't', :artist_id, 200000, 'original', 'explicit', '', "
            " true, 'v1', 1, :now)"
        ),
        {"id": track_id, "artist_id": artist_id, "now": datetime.now(timezone.utc)},
    )
    return track_id


async def _insert_user(settings: Settings, *, suffix: str) -> uuid.UUID:
    """Un `app_user` mínimo, nunca usado para login real (mismo patrón que
    `test_acquisition_convergence.py::_insert_user`)."""
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Pertenencia', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-pertenencia-{suffix}",
            "email": f"acq-pertenencia-{suffix}@example.test",
        },
    )
    return user_id


async def _insert_job(connection: AsyncConnection, *, track_id: uuid.UUID, state: str) -> uuid.UUID:
    job_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO acquisition_job "
            "(id, track_id, variant_key, state, created_at, first_eligible_at) "
            "VALUES (:id, :track_id, 'v1', :state, :now, :now)"
        ),
        {"id": job_id, "track_id": track_id, "state": state, "now": datetime.now(timezone.utc)},
    )
    return job_id


async def _insert_requester(
    connection: AsyncConnection, *, job_id: uuid.UUID, user_id: uuid.UUID, state: str = "active"
) -> None:
    await connection.execute(
        text(
            "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
            "VALUES (:id, :job_id, :user_id, 'explicit_download', :state)"
        ),
        {"id": uuid.uuid4(), "job_id": job_id, "user_id": user_id, "state": state},
    )


async def test_usuario_sin_relacion_con_el_job_no_obtiene_su_estado(
    test_db_env: Settings,
) -> None:
    """Caso 1: B, sin ninguna relación con el job de A, pide su
    estado -- `None`.

    Una mutación que cambiara el `WHERE` de `_READ_OWN_DOWNLOAD_SQL` a
    `(jr.user_id = :user_id OR true)` (lo medido por el encargo) dejaría a B
    leer el job de A: este `assert` se volvería `None is not None` y la
    prueba rompería.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id)
            user_a = await _insert_user(test_db_env, suffix="duena")
            user_b = await _insert_user(test_db_env, suffix="ajena")
            job_id = await _insert_job(connection, track_id=track_id, state="queued")
            await _insert_requester(connection, job_id=job_id, user_id=user_a)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        snapshot_para_b = await service.read_own_download(job_id=job_id, user_id=user_b)

        # Caso 2, la contraprueba: sin ella, el `None` de arriba se cumpliría
        # igual con un `WHERE` roto que bloqueara a todo el mundo, A
        # incluida. Si una mutación borrara el filtro de pertenencia por
        # completo (p.ej. quitando la cláusula `jr.user_id = :user_id` sin
        # sustituirla por nada), este segundo `assert` seguiría pasando, pero
        # el de arriba habría dejado de proteger nada -- de ahí que ambos
        # vivan en el mismo test, no en dos separados que pudieran mutarse
        # por separado y aun así quedar en verde.
        snapshot_para_a = await service.read_own_download(job_id=job_id, user_id=user_a)
    finally:
        await service._engine.dispose()

    assert snapshot_para_b is None, (
        "B no tiene relación con este job y no puede obtener su estado "
        f"(D-83), pero obtuvo {snapshot_para_b!r}"
    )

    assert snapshot_para_a is not None, (
        "A es la solicitante real del job y sí tiene que obtener su estado"
    )
    assert snapshot_para_a.job_id == job_id
    assert snapshot_para_a.track_id == track_id


async def test_job_inexistente_es_indistinguible_de_job_ajeno(
    test_db_env: Settings,
) -> None:
    """Caso 3: un `job_id` que no existe en absoluto también da
    `None`, igual que el caso del job ajeno de arriba -- ambas situaciones
    tienen que ser indistinguibles para quien llama, por construcción.
    """
    user_id = await _insert_user(test_db_env, suffix="sinjob")

    service = _service(test_db_env)
    try:
        snapshot = await service.read_own_download(job_id=uuid.uuid4(), user_id=user_id)
    finally:
        await service._engine.dispose()

    assert snapshot is None
