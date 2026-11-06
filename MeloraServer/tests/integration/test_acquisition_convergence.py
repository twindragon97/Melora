"""ADR-0005 §15 (I1): la convergencia tiene que sostenerse bajo contención real.

N peticiones **simultáneas** de la misma `(track_id, variant_key)`, cada una de
un usuario distinto, tienen que acabar en **un** `acquisition_job` y **N**
filas de `job_requester`. `test_acquisition_service.py` (si existe) puede
razonar en secuencia sobre `store.create_job_if_absent`; eso no demuestra esta
invariante, porque una ejecución secuencial nunca hace que dos transacciones
compitan por la misma fila. Aquí sí: `asyncio.gather` sobre **N conexiones
reales y separadas** a `melora_ci`, cada una con su propia transacción.

Por qué una conexión por petición y no una compartida: `AcquisitionService`
abre su propia transacción por llamada (`self._engine.begin()` dentro de
`ensure_playable`), así que para que la carrera sea real cada llamada
concurrente necesita su propio `AsyncEngine`/conexión -- compartir una sola
conexión serializaría las peticiones sin que ninguna línea de este fichero lo
dijera. `poolclass=NullPool` en cada motor fuerza una conexión física nueva
por cada uno, en vez de confiar en que el pool interno reparta varias.

La mecánica que hace esto seguro, no solo probable: el `INSERT ... ON
CONFLICT ... WHERE state NOT IN (...) DO NOTHING` de
`store.create_job_if_absent` compite por el mismo índice único parcial
(`ux_acquisition_job_active_per_variant`, migración `0016`). Postgres
serializa las transacciones que chocan en esa fila -- la segunda espera a que
la primera confirme o deshaga antes de decidir si hay conflicto -- así que no
hace falta ningún `lock` de aplicación para que como mucho una gane la
creación; las demás, al perder, vuelven a `store.find_live_job` y se
adjuntan como solicitantes del job que ganó (`service.py`, rama
`concurrent_job`).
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
from melora.acquisition.service import AcquisitionService, EnsureOutcome
from melora.acquisition.settings import AcquisitionSettings
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

#: Mismas tablas que `test_catalog_availability.py`/`test_matching_routes.py`
#: truncan antes y después: la cola de admisión depende del catálogo
#: (`track`, `artist`) y hay que dejarlo limpio para la próxima prueba.
_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)

_CANTIDAD_DE_SOLICITANTES = 8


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
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-convergencia-%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-convergencia-%'"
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

    Esta prueba ejerce la convergencia de E3, no E1: sin un
    `track_recording`, `ensure_playable` rechazaría la petición antes de
    llegar a la parte que aquí importa. Las pruebas de E1 en sí
    (`test_acquisition_e1_identity.py`) son las que seedean -- o
    deliberadamente omiten -- este mapeo a propósito.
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
    """Un `app_user` mínimo: el hash es una constante inválida, nunca se hace
    login con estas cuentas, solo hacen falta como clave ajena de
    `job_requester.user_id`. Mismo patrón que `test_audit_purge.py::_insert_user`.
    """
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Convergencia', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-convergencia-{suffix}",
            "email": f"acq-convergencia-{suffix}@example.test",
        },
    )
    return user_id


def _service_for_new_connection(settings: Settings) -> tuple[AcquisitionService, AsyncEngine]:
    """Un `AcquisitionService` con su **propio** motor, `NullPool`.

    Cada llamador concurrente necesita el suyo: así cada `ensure_playable`
    abre una conexión física nueva, en vez de compartir una que serializaría
    las peticiones y escondería la condición de carrera que esta prueba
    quiere ejercer. El rol es `melora_app`, el mismo que usa la ruta HTTP real
    (`0016_acquisition.py` concede a `melora_app` exactamente lo que
    `acquisition_job`/`job_requester` necesitan).
    """
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    service = AcquisitionService(
        engine=engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
    )
    return service, engine


async def test_n_peticiones_simultaneas_de_la_misma_variante_convergen_en_un_job(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id, variant_key="v1")
    finally:
        await owner_engine.dispose()

    user_ids = [
        await _insert_user(test_db_env, suffix=str(i))
        for i in range(_CANTIDAD_DE_SOLICITANTES)
    ]

    servicios_y_motores = [
        _service_for_new_connection(test_db_env) for _ in user_ids
    ]

    try:
        # `asyncio.gather`, no un bucle `for ... await`: las `N` peticiones
        # salen a la vez y compiten de verdad por el índice único parcial.
        resultados = await asyncio.gather(
            *(
                servicio.ensure_playable(
                    track_id=track_id,
                    variant_key="v1",
                    user_id=user_id,
                    origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
                )
                for (servicio, _), user_id in zip(servicios_y_motores, user_ids)
            )
        )
    finally:
        for _, motor in servicios_y_motores:
            await motor.dispose()

    assert all(
        resultado.outcome is EnsureOutcome.ACCEPTED for resultado in resultados
    ), [resultado.outcome for resultado in resultados]

    job_ids = {resultado.job_id for resultado in resultados}
    assert len(job_ids) == 1, (
        "las N peticiones concurrentes tendrían que converger en el mismo "
        f"job_id, y hay {len(job_ids)}: {job_ids}"
    )

    filas_job = await _owner_rows(
        test_db_env,
        "SELECT id, state FROM acquisition_job WHERE track_id = :track_id "
        "AND variant_key = 'v1'",
        {"track_id": track_id},
    )
    assert len(filas_job) == 1, (
        "tiene que haber exactamente un acquisition_job para esta variante, "
        f"y hay {len(filas_job)}"
    )
    assert filas_job[0]["id"] == job_ids.pop()

    filas_solicitante = await _owner_rows(
        test_db_env,
        "SELECT user_id, state FROM job_requester WHERE job_id = :job_id",
        {"job_id": filas_job[0]["id"]},
    )
    assert len(filas_solicitante) == _CANTIDAD_DE_SOLICITANTES, (
        "cada usuario distinto tiene que quedar como solicitante propio, y "
        f"hay {len(filas_solicitante)} filas para {_CANTIDAD_DE_SOLICITANTES} usuarios"
    )
    assert {fila["user_id"] for fila in filas_solicitante} == set(user_ids)
    assert all(fila["state"] == "active" for fila in filas_solicitante)
