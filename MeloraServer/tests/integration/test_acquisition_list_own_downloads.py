"""`store.list_own_downloads`, con filas reales en `melora_ci` (CR, M13).

`GET /me/downloads` usa esta consulta para decidir qué ofrece cancelar al
cliente. Antes de este arreglo, `_LIST_OWN_DOWNLOADS_SQL` filtraba **solo**
por `jr.state IN ('active', 'paused')` y nunca excluía el estado del job --
al contrario que sus dos hermanas (`_COUNT_ACTIVE_REQUESTS_SQL` y
`_FIND_OWN_ACTIVE_JOB_STATES_SQL`, que sí llevan `j.state NOT IN
(TERMINAL_STATES_SQL)`). La causa de que eso importara: nada escribe nunca
`RequesterState.FULFILLED` cuando el worker publica un job (`models.py`), así
que un `job_requester` se queda `active` para siempre después de que su job
termine. Resultado medido: un job `available` con un solicitante `active`
salía en `GET /me/downloads` indefinidamente, pese a que el docstring de la
función decía que la colección era solo de lo "vivo".

Dos casos, los dos necesarios juntos (ninguno por separado demuestra el
arreglo):

1. Un job `available` (terminal) con un solicitante `active` -- **no** debe
   salir en la lista. Es el caso que de verdad importa.
2. Un job `queued` (no terminal) con un solicitante `active` -- **sí** debe
   salir. Sin esta contraprueba, una consulta rota que no devolviera nunca
   nada pasaría igual el caso 1.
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

#: Mismas tablas que el resto de `test_acquisition_*`.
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
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-list-descargas-%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-list-descargas-%'"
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


async def _insert_track(
    connection: AsyncConnection, artist_id: uuid.UUID, *, variant_key: str
) -> uuid.UUID:
    """Solo hace falta como clave ajena de `acquisition_job.track_id`.

    Esta prueba ejerce la consulta de `list_own_downloads`, no E1: no hace
    falta `track_recording` (mismo criterio que
    `test_acquisition_read_own_download_ownership.py::_insert_track`).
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
    return track_id


async def _insert_user(settings: Settings, *, suffix: str) -> uuid.UUID:
    """Un `app_user` mínimo, nunca usado para login real (mismo patrón que
    `test_acquisition_convergence.py::_insert_user`)."""
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Lista', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-list-descargas-{suffix}",
            "email": f"acq-list-descargas-{suffix}@example.test",
        },
    )
    return user_id


async def _insert_asset(connection: AsyncConnection) -> uuid.UUID:
    """Un `audio_asset` `available` mínimo (mismo patrón que
    `test_catalog_availability.py::_insert_asset`).

    Hace falta porque `ck_acquisition_job_available_needs_asset` exige que un
    job `available` lleve `resulting_asset_id`: un job terminado sin asset no
    es un dato que Postgres deje sembrar, y sembrarlo así es justo "parecerse
    a un job real" en vez de forzar el `CHECK`.
    """
    asset_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, "
            "container, codec, bitrate_bps, sample_rate_hz, channels, "
            "duration_ms_measured, source_kind, source_ref, acquired_at, "
            "acquired_by_source_id, state) "
            "VALUES (:id, :sha256, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, "
            "200000, 'youtube_music', 'video-id', :now, NULL, 'available')"
        ),
        {"id": asset_id, "sha256": uuid.uuid4().hex, "now": datetime.now(timezone.utc)},
    )
    return asset_id


async def _insert_job(
    connection: AsyncConnection,
    *,
    track_id: uuid.UUID,
    variant_key: str,
    state: str,
    asset_id: uuid.UUID | None = None,
) -> uuid.UUID:
    job_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO acquisition_job "
            "(id, track_id, variant_key, state, created_at, first_eligible_at, "
            " terminal_at, resulting_asset_id) "
            "VALUES (:id, :track_id, :variant_key, :state, :now, :now, "
            " :terminal_at, :asset_id)"
        ),
        {
            "id": job_id,
            "track_id": track_id,
            "variant_key": variant_key,
            "state": state,
            "now": datetime.now(timezone.utc),
            # Solo un job terminal lleva `terminal_at`; el ADR no lo exige
            # para `queued`, y escribirlo igual no cambiaría lo que esta
            # prueba comprueba, pero sembrar un `available` sin él sería un
            # dato sembrado que no se parece a uno real.
            "terminal_at": datetime.now(timezone.utc) if state == "available" else None,
            "asset_id": asset_id,
        },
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


async def test_job_terminal_con_solicitante_activo_no_sale_en_la_lista(
    test_db_env: Settings,
) -> None:
    """Caso 1: un job `available` con un solicitante `active` no debe salir
    en `GET /me/downloads` -- es una descarga ya terminada, no una "viva".

    Antes del arreglo, `_LIST_OWN_DOWNLOADS_SQL` no miraba `j.state` en
    absoluto y esta aserción fallaba: el job aparecía en la lista para
    siempre, porque nada escribe `RequesterState.FULFILLED` al publicar.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id, variant_key="v1")
            user_id = await _insert_user(test_db_env, suffix="terminada")
            asset_id = await _insert_asset(connection)
            job_id = await _insert_job(
                connection,
                track_id=track_id,
                variant_key="v1",
                state="available",
                asset_id=asset_id,
            )
            await _insert_requester(connection, job_id=job_id, user_id=user_id)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        downloads = await service.list_own_downloads(user_id=user_id)
    finally:
        await service._engine.dispose()

    job_ids = {download.job_id for download in downloads.jobs}
    assert job_id not in job_ids, (
        "El job ya está `available` (terminado): no debe listarse como "
        f"descarga viva, pero `list_own_downloads` devolvió {downloads!r}"
    )


async def test_job_en_cola_con_solicitante_activo_si_sale_en_la_lista(
    test_db_env: Settings,
) -> None:
    """Contraprueba del caso 1: un job `queued` (no terminal) con un
    solicitante `active` sí debe salir.

    Sin este caso, una consulta rota que no devolviera nunca nada pasaría
    igual el `assert` del test anterior -- el mismo motivo por el que
    `test_acquisition_read_own_download_ownership.py` exige la contraprueba
    del dueño real junto al caso de B.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id, variant_key="v1")
            user_id = await _insert_user(test_db_env, suffix="encola")
            job_id = await _insert_job(
                connection, track_id=track_id, variant_key="v1", state="queued"
            )
            await _insert_requester(connection, job_id=job_id, user_id=user_id)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        downloads = await service.list_own_downloads(user_id=user_id)
    finally:
        await service._engine.dispose()

    job_ids = {download.job_id for download in downloads.jobs}
    assert job_id in job_ids, (
        "El job sigue `queued` (no terminal): tiene que listarse como "
        f"descarga viva, pero `list_own_downloads` devolvió {downloads!r}"
    )


async def test_versioned_read_es_de_solo_lectura_repeatable_read_y_entrega_la_version(
    test_db_env: Settings,
) -> None:
    """Ayudante único de lectura (M19 S2b): la transacción es `REPEATABLE READ`
    y `READ ONLY`, y la versión entregada es la del usuario.
    """
    from sqlalchemy.exc import DBAPIError

    from melora.data.versioned_read import versioned_read

    user_id = await _insert_user(test_db_env, suffix="vread")
    service = _service(test_db_env)
    try:
        async with versioned_read(service._engine, user_id=user_id) as (connection, version):
            isolation = (await connection.execute(text("SHOW transaction_isolation"))).scalar_one()
            read_only = (await connection.execute(text("SHOW transaction_read_only"))).scalar_one()
        assert isolation == "repeatable read"
        assert read_only == "on"
        # La versión exacta del contador del usuario, no un número cualquiera.
        assert version == await _counter(test_db_env, user_id)

        with pytest.raises(DBAPIError):
            async with versioned_read(service._engine, user_id=user_id) as (connection, _):
                await connection.execute(
                    text("UPDATE user_download_version SET version = version + 1")
                )
    finally:
        await service._engine.dispose()


async def _counter(settings: Settings, user_id: uuid.UUID) -> int:
    """El contador `user_download_version` leído con el rol propietario."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT version FROM user_download_version WHERE user_id = :u"),
                {"u": user_id},
            )
            return int(result.scalar_one())
    finally:
        await engine.dispose()


async def _seed_queued_job(
    settings: Settings, *, artist_id: uuid.UUID, user_id: uuid.UUID, variant_key: str
) -> uuid.UUID:
    """Un job `queued` con un solicitante `active` de `user_id`, en su propia
    transacción: confirma y sube el contador del usuario."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            track_id = await _insert_track(connection, artist_id, variant_key=variant_key)
            job_id = await _insert_job(
                connection, track_id=track_id, variant_key=variant_key, state="queued"
            )
            await _insert_requester(connection, job_id=job_id, user_id=user_id)
            return job_id
    finally:
        await engine.dispose()


async def test_versioned_read_la_version_y_las_filas_son_de_la_misma_foto(
    test_db_env: Settings,
) -> None:
    """Spec M19 §5 S2-IT: un cambio confirmado por otra conexión *después* de
    entrar al bloque no se ve dentro (ni filas ni versión), y una lectura
    nueva fuera ve el cambio con la versión siguiente."""
    from melora.acquisition import store
    from melora.data.versioned_read import versioned_read

    user_id = await _insert_user(test_db_env, suffix="foto")
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
    finally:
        await owner_engine.dispose()
    first_job = await _seed_queued_job(
        test_db_env, artist_id=artist_id, user_id=user_id, variant_key="v1"
    )

    service = _service(test_db_env)
    try:
        async with versioned_read(service._engine, user_id=user_id) as (connection, version):
            seeded_version = version
            assert seeded_version == await _counter(test_db_env, user_id)

            # Otra conexión confirma un cambio de descargas del mismo usuario
            # después de tomada la foto.
            second_job = await _seed_queued_job(
                test_db_env, artist_id=artist_id, user_id=user_id, variant_key="v2"
            )
            assert await _counter(test_db_env, user_id) == seeded_version + 1

            rows = await store.list_own_downloads(connection, user_id=user_id)
            inside_job_ids = {row.job_id for row in rows}
            inside_version = await connection.scalar(
                text("SELECT version FROM user_download_version WHERE user_id = :u"),
                {"u": user_id},
            )

        assert inside_job_ids == {first_job}, (
            "Dentro del bloque se coló el cambio confirmado después de la foto: "
            f"{inside_job_ids!r}"
        )
        assert inside_version == seeded_version

        async with versioned_read(service._engine, user_id=user_id) as (connection, version):
            after_rows = await store.list_own_downloads(connection, user_id=user_id)
        assert {row.job_id for row in after_rows} == {first_job, second_job}
        assert version == seeded_version + 1
    finally:
        await service._engine.dispose()


async def test_versioned_read_entrega_la_version_del_usuario_y_no_la_de_otro(
    test_db_env: Settings,
) -> None:
    """R2-m3: la versión es la del usuario pedido. Con dos usuarios en
    contadores distintos, una consulta sin el filtro por usuario fallaría."""
    from melora.data.versioned_read import versioned_read

    user_a = await _insert_user(test_db_env, suffix="vera")
    user_b = await _insert_user(test_db_env, suffix="verb")
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
    finally:
        await owner_engine.dispose()
    # A: un cambio. B: dos cambios, cada uno en su transacción.
    await _seed_queued_job(test_db_env, artist_id=artist_id, user_id=user_a, variant_key="a1")
    await _seed_queued_job(test_db_env, artist_id=artist_id, user_id=user_b, variant_key="b1")
    await _seed_queued_job(test_db_env, artist_id=artist_id, user_id=user_b, variant_key="b2")
    expected_a = await _counter(test_db_env, user_a)
    expected_b = await _counter(test_db_env, user_b)
    assert expected_a != expected_b

    service = _service(test_db_env)
    try:
        async with versioned_read(service._engine, user_id=user_a) as (_, version_a):
            pass
        async with versioned_read(service._engine, user_id=user_b) as (_, version_b):
            pass
    finally:
        await service._engine.dispose()
    assert (version_a, version_b) == (expected_a, expected_b)
