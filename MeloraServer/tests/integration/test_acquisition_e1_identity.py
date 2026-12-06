"""Identidad confirmada y vigente, antes de admitir nada.

`AcquisitionService.ensure_playable` resuelve la identidad en dos pasos, en
este orden (`service.py`, comentario junto a `resolve_live_track_id`):

1. **Vigente**: sigue `track.merged_into_id` hasta la pista que sobrevive.
2. **Confirmada**: sobre esa pista vigente, exige una fila en
   `track_recording` (`matching_store.confirmed_identity_of`). Un
   `match_candidate` sin resolver no cuenta -- el ADR dice expresamente que
   "un `CandidateMatch` no puede entrar en el pipeline".

Las pruebas de este fichero son las que `test_acquisition_convergence.py`
señala como dueñas de seedear -- o deliberadamente omitir -- el mapeo de
`track_recording`; esa otra prueba ejerce la convergencia y necesita
identidad confirmada desde el principio para no confundir sus propios
resultados con un rechazo por identidad.

El caso que más importa aquí es la fusión (`test_pista_fusionada_...`): antes
de resolver la identidad, dos peticiones sobre `(A, variant)` y `(B, variant)` -- A fusionada en
B -- creaban **dos** jobs en paralelo, uno bajo cada `track_id`, porque el
índice único parcial de `0016` compara por `track_id` y estos dos son
distintos en la tabla aunque representen la misma pista. Resolver la
identidad vigente *antes* de tocar la pool, la cuota y la convergencia es lo
que hace que ambas peticiones acaben comparando el mismo `(track_id,
variant_key)` -- el de la superviviente -- y por tanto converjan en el mismo
job.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import RequesterOrigin
from melora.acquisition.service import (
    AcquisitionService,
    EnsureOutcome,
    TrackIdentityNotConfirmedError,
)
from melora.acquisition.settings import AcquisitionSettings
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

#: Mismas tablas que `test_acquisition_convergence.py` trunca: la admisión
#: depende del catálogo (`track`, `artist`) y hay que dejarlo limpio para la
#: próxima prueba.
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
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-e1-%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-e1-%'"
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
    connection: AsyncConnection,
    artist_id: uuid.UUID,
    *,
    variant_key: str,
    merged_into_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Una pista, con o sin fusión. **Sin** `track_recording`: cada prueba
    decide si confirma identidad llamando a `_confirm_identity` por separado,
    para que quede explícito en el cuerpo de la prueba qué pista tiene
    mapeo y cuál no -- que es justo lo que distingue esta comprobación.
    """
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track "
            "(id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
            " version_type, explicitness, version_label, is_official_audio, "
            " variant_key, normalizer_version, merged_into_id, created_at) "
            "VALUES (:id, 'T', 't', :artist_id, 200000, 'original', 'explicit', '', "
            " true, :variant_key, 1, :merged_into_id, :now)"
        ),
        {
            "id": track_id,
            "artist_id": artist_id,
            "variant_key": variant_key,
            "merged_into_id": merged_into_id,
            "now": datetime.now(timezone.utc),
        },
    )
    return track_id


async def _confirm_identity(connection: AsyncConnection, track_id: uuid.UUID) -> None:
    """Confirma la identidad de `track_id`: una fila en
    `track_recording`, no un `match_candidate` sin resolver.
    """
    await connection.execute(
        text(
            "INSERT INTO track_recording (id, track_id, video_id, confidence) "
            "VALUES (:id, :track_id, :video_id, 'asserted')"
        ),
        {"id": uuid.uuid4(), "track_id": track_id, "video_id": f"video-{track_id}"},
    )


async def _insert_user(settings: Settings, *, suffix: str) -> uuid.UUID:
    """Mismo patrón que `test_acquisition_convergence.py::_insert_user`."""
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'E1', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-e1-{suffix}",
            "email": f"acq-e1-{suffix}@example.test",
        },
    )
    return user_id


def _service(settings: Settings) -> tuple[AcquisitionService, AsyncEngine]:
    """Un `AcquisitionService` con su propio motor, igual que
    `test_acquisition_convergence.py::_service_for_new_connection`: quien
    llama tiene que `dispose()` el motor devuelto, no uno que viva escondido
    dentro del servicio.
    """
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    service = AcquisitionService(
        engine=engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
    )
    return service, engine


async def test_sin_identidad_confirmada_no_crea_job_ni_requester(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            # Deliberadamente sin `_confirm_identity`: esta pista no tiene
            # ningún mapeo a `video_id`.
            track_id = await _insert_track(connection, artist_id, variant_key="v1")
    finally:
        await owner_engine.dispose()

    user_id = await _insert_user(test_db_env, suffix="sin-identidad")

    service, engine = _service(test_db_env)
    try:
        with pytest.raises(TrackIdentityNotConfirmedError):
            await service.ensure_playable(
                track_id=track_id,
                variant_key="v1",
                user_id=user_id,
                origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
            )
    finally:
        await engine.dispose()

    # Que la llamada lance la excepción no demuestra que no escribiera nada
    # antes de lanzarla: hay que comprobar las dos tablas.
    filas_job = await _owner_rows(
        test_db_env,
        "SELECT id FROM acquisition_job WHERE track_id = :track_id",
        {"track_id": track_id},
    )
    assert filas_job == [], (
        f"no debería haberse creado ningún acquisition_job, y hay {filas_job}"
    )

    filas_solicitante = await _owner_rows(
        test_db_env, "SELECT id FROM job_requester"
    )
    assert filas_solicitante == [], (
        "no debería haberse creado ninguna fila de job_requester, y hay "
        f"{filas_solicitante}"
    )


async def test_pista_fusionada_converge_con_el_job_de_la_superviviente(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            # B sobrevive y tiene identidad confirmada. A se fusiona en B
            # -- A no necesita su propia identidad confirmada: el pipeline
            # nunca la mira, porque resuelve la vigente (B) antes de
            # preguntar por la confirmación.
            superviviente_id = await _insert_track(
                connection, artist_id, variant_key="variant-b"
            )
            await _confirm_identity(connection, superviviente_id)
            fusionada_id = await _insert_track(
                connection,
                artist_id,
                variant_key="variant-a",
                merged_into_id=superviviente_id,
            )
    finally:
        await owner_engine.dispose()

    user_a = await _insert_user(test_db_env, suffix="fusion-a")
    user_b = await _insert_user(test_db_env, suffix="fusion-b")

    # Primera petición, bajo la identidad retirada (A) y su propio
    # variant_key -- el que `VariantKeyMismatchError` exige que coincida con
    # la fila de A, no con la de B.
    service_a, engine_a = _service(test_db_env)
    try:
        resultado_a = await service_a.ensure_playable(
            track_id=fusionada_id,
            variant_key="variant-a",
            user_id=user_a,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
    finally:
        await engine_a.dispose()

    assert resultado_a.outcome is EnsureOutcome.ACCEPTED, resultado_a
    assert resultado_a.track_id == superviviente_id, (
        "el resultado tiene que llevar la identidad vigente (B), no la "
        f"pedida (A): {resultado_a}"
    )

    # Segunda petición, directamente bajo la identidad superviviente (B) y
    # su propio variant_key. Sin resolver la identidad vigente esto habría creado un **segundo**
    # job -- distinto `track_id` en la fila, el índice único parcial nunca
    # lo habría visto como el mismo.
    service_b, engine_b = _service(test_db_env)
    try:
        resultado_b = await service_b.ensure_playable(
            track_id=superviviente_id,
            variant_key="variant-b",
            user_id=user_b,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
    finally:
        await engine_b.dispose()

    assert resultado_b.outcome is EnsureOutcome.ACCEPTED, resultado_b
    assert resultado_b.track_id == superviviente_id
    assert resultado_b.job_id == resultado_a.job_id, (
        "las dos peticiones -- una por la identidad retirada, otra por la "
        "vigente -- tienen que converger en el mismo job, y no es así: "
        f"{resultado_a.job_id} != {resultado_b.job_id}"
    )

    filas_job = await _owner_rows(
        test_db_env,
        "SELECT id, track_id FROM acquisition_job WHERE track_id IN (:a, :b)",
        {"a": fusionada_id, "b": superviviente_id},
    )
    assert len(filas_job) == 1, (
        f"tiene que haber exactamente un acquisition_job, y hay {filas_job}"
    )
    assert filas_job[0]["track_id"] == superviviente_id

    filas_solicitante = await _owner_rows(
        test_db_env,
        "SELECT user_id FROM job_requester WHERE job_id = :job_id",
        {"job_id": filas_job[0]["id"]},
    )
    assert {fila["user_id"] for fila in filas_solicitante} == {user_a, user_b}


async def test_pista_con_identidad_confirmada_y_sin_fusionar_se_admite_con_normalidad(
    test_db_env: Settings,
) -> None:
    """Contraprueba: sin esta prueba, las dos de arriba se cumplirían
    igual de bien si `ensure_playable` rechazara cualquier cosa -- hay que
    demostrar también que el camino normal (identidad confirmada, sin
    fusión) sigue admitiendo.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id, variant_key="v1")
            await _confirm_identity(connection, track_id)
    finally:
        await owner_engine.dispose()

    user_id = await _insert_user(test_db_env, suffix="normal")

    service, engine = _service(test_db_env)
    try:
        resultado = await service.ensure_playable(
            track_id=track_id,
            variant_key="v1",
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
    finally:
        await engine.dispose()

    assert resultado.outcome is EnsureOutcome.ACCEPTED, resultado
    assert resultado.track_id == track_id
    assert resultado.job_id is not None

    filas_job = await _owner_rows(
        test_db_env,
        "SELECT id FROM acquisition_job WHERE track_id = :track_id",
        {"track_id": track_id},
    )
    assert len(filas_job) == 1
    assert filas_job[0]["id"] == resultado.job_id


async def test_cadena_de_fusion_de_varios_saltos_termina_en_la_superviviente_final(
    test_db_env: Settings,
) -> None:
    """A fusionada en B, fusionada en C: `resolve_live_track_id` sigue la
    cadena entera (muy por debajo de `_MAX_MERGE_CHAIN_DEPTH = 20`, así que
    esto no roza el techo) y resuelve en C, no en B.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            final_id = await _insert_track(
                connection, artist_id, variant_key="variant-c"
            )
            await _confirm_identity(connection, final_id)
            intermedia_id = await _insert_track(
                connection,
                artist_id,
                variant_key="variant-b",
                merged_into_id=final_id,
            )
            primera_id = await _insert_track(
                connection,
                artist_id,
                variant_key="variant-a",
                merged_into_id=intermedia_id,
            )
    finally:
        await owner_engine.dispose()

    user_id = await _insert_user(test_db_env, suffix="cadena")

    service, engine = _service(test_db_env)
    try:
        resultado = await service.ensure_playable(
            track_id=primera_id,
            variant_key="variant-a",
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
    finally:
        await engine.dispose()

    assert resultado.outcome is EnsureOutcome.ACCEPTED, resultado
    assert resultado.track_id == final_id, (
        "la cadena A->B->C tiene que resolver en C, no quedarse en el "
        f"intermedio B: {resultado}"
    )

    filas_job = await _owner_rows(
        test_db_env,
        "SELECT track_id FROM acquisition_job WHERE id = :job_id",
        {"job_id": resultado.job_id},
    )
    assert len(filas_job) == 1
    assert filas_job[0]["track_id"] == final_id
