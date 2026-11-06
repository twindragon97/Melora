"""H3 (ADR-0005 §7.4): la carrera cancelar / volver-a-pedir.

Cita literal del ADR: *"la inserción de un solicitante toma el bloqueo de la
fila del job. No hay estado intermedio observable donde una petición se
pierda."* El mecanismo que lo sostiene es el `FOR UPDATE` de
`store.find_live_job` (usado por `ensure_playable`) contra el mismo `FOR
UPDATE` por `id` de `store.lock_job` (usado por `withdraw_request`): las dos
rutas bloquean la **misma fila** de `acquisition_job`, así que Postgres las
serializa aunque las dos transacciones salgan a la vez.

Escenario: A es el único solicitante vivo de un job no reclamado (`queued`).
A retira su solicitud **a la vez que** B pide la misma variante por primera
vez. Hay exactamente dos entrelazados correctos, según quién gane el bloqueo
de la fila primero:

1. A gana primero: su retirada cierra el job (`cancelled`, regla 3, "no
   reclamado") antes de que B llegue a `find_live_job`. Para B ya no hay job
   vivo que ver -- `find_live_job` filtra los terminales -- así que B crea
   **un job nuevo** y queda como su único solicitante activo.
2. B gana primero: `find_live_job` ve el job todavía vivo y B se adjunta
   (`attach_requester`) **antes** de que la retirada de A cuente cuántos
   solicitantes quedan. Cuando A por fin marca su fila `cancelled` y cuenta,
   `has_live_requesters` ya ve a B -- regla 2, el job sigue para quien queda.

Lo que **no** puede pasar nunca, sea cual sea el orden: que el job quede
`cancelled` y B siga apuntando a él como solicitante activo. Eso sería
exactamente la petición perdida en silencio que el ADR prohíbe -- B cree que
tiene un job que, en realidad, nunca va a avanzar ni a limpiarse por su
cuenta porque ya está en estado terminal.

Esta prueba no existía antes de D-35: sin `withdraw_request` no había ningún
camino que escribiera `cancelled` desde fuera del worker, así que el `FOR
UPDATE` de `find_live_job` nunca tenía con qué competir. Quitándolo a mano
(comentando la cláusula) la batería entera de unit/integración sigue en
verde -- es esta prueba la que lo ejercita.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import JobState, RequesterOrigin
from melora.acquisition.service import AcquisitionService, EnsureOutcome, WithdrawOutcome
from melora.acquisition.settings import AcquisitionSettings
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

#: Mismo juego de tablas que el resto de `tests/integration/test_acquisition_*`.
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
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-carrera-%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-carrera-%'"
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
    """Identidad confirmada (E1): sin `track_recording`, `ensure_playable`
    de B rechazaría la petición antes de llegar a la carrera que aquí
    importa. Mismo patrón que `test_acquisition_convergence.py`.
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
        "VALUES (:id, :username, :email, 'Carrera', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-carrera-{suffix}",
            "email": f"acq-carrera-{suffix}@example.test",
        },
    )
    return user_id


async def test_retirar_el_ultimo_solicitante_a_la_vez_que_otro_pide_no_pierde_la_peticion(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id, variant_key="v1")

            user_a = await _insert_user(test_db_env, suffix="a")
            user_b = await _insert_user(test_db_env, suffix="b")

            # Job "no reclamado" (regla 3): si A se queda sin solicitantes, se
            # cancela de inmediato, sin la señal cooperativa de
            # `cancel_requested`. Es la rama más exigente para la carrera: no
            # hay ventana de worker, el cierre es instantáneo dentro de la
            # misma transacción de A.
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
                    "VALUES (:id, :job_id, :user_id, 'explicit_download', 'active')"
                ),
                {"id": uuid.uuid4(), "job_id": job_id, "user_id": user_a},
            )
    finally:
        await owner_engine.dispose()

    # Un `AsyncEngine` (`NullPool`) por llamador, como en
    # `test_acquisition_convergence.py`: cada `withdraw_request`/
    # `ensure_playable` abre su propia transacción, y para que la carrera sea
    # real cada una necesita su propia conexión física.
    engine_a = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    engine_b = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    service_a = AcquisitionService(
        engine=engine_a, settings=AcquisitionSettings(max_active_requests_per_user=None)
    )
    service_b = AcquisitionService(
        engine=engine_b, settings=AcquisitionSettings(max_active_requests_per_user=None)
    )
    try:
        withdraw_resultado, ensure_resultado = await asyncio.gather(
            service_a.withdraw_request(job_id=job_id, user_id=user_a),
            service_b.ensure_playable(
                track_id=track_id,
                variant_key="v1",
                user_id=user_b,
                origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
            ),
        )
    finally:
        await engine_a.dispose()
        await engine_b.dispose()

    assert withdraw_resultado is WithdrawOutcome.WITHDRAWN
    assert ensure_resultado.outcome is EnsureOutcome.ACCEPTED, ensure_resultado

    fila_job_original = await _owner_rows(
        test_db_env,
        "SELECT state FROM acquisition_job WHERE id = :id",
        {"id": job_id},
    )
    assert len(fila_job_original) == 1
    estado_job_original = JobState(fila_job_original[0]["state"])

    fila_requester_b = await _owner_rows(
        test_db_env,
        "SELECT job_id, state FROM job_requester WHERE user_id = :user_id AND state = 'active'",
        {"user_id": user_b},
    )
    assert len(fila_requester_b) == 1, (
        "B tiene que tener exactamente una fila de solicitante activa tras "
        f"la carrera, y tiene {len(fila_requester_b)}"
    )
    job_id_de_b = fila_requester_b[0]["job_id"]

    if job_id_de_b == job_id:
        # Entrelazado 2: B ganó el bloqueo primero y se adjuntó al job
        # original antes de que A contara los solicitantes vivos. El job
        # tiene que seguir vivo -- la regla 2 dice que si queda alguien, el
        # job sigue -- y en particular no puede haber quedado cancelado.
        assert estado_job_original is not JobState.CANCELLED, (
            "B quedó como solicitante activo del job original, pero el job "
            f"está en {estado_job_original}: la petición de B se perdió."
        )
    else:
        # Entrelazado 1: A ganó el bloqueo primero y canceló el job antes de
        # que B llegara a `find_live_job`. El job original tiene que estar
        # `cancelled` -- no vivo y huérfano -- y B tiene que haber recibido
        # un job nuevo y distinto del que acaba de morir.
        assert estado_job_original is JobState.CANCELLED, (
            "A ganó la carrera (B no se adjuntó al job original), pero el "
            f"job original quedó en {estado_job_original} en vez de cancelled."
        )

    # Lo que nunca puede pasar, sea cual sea el entrelazado: que el job
    # original esté cancelado y B conste como su solicitante activo. Las dos
    # ramas de arriba ya lo descartan, pero se deja explícito aquí como la
    # invariante conjunta que esta prueba existe para proteger.
    assert not (job_id_de_b == job_id and estado_job_original is JobState.CANCELLED), (
        "Estado inconsistente: B es solicitante activo de un job cancelado."
    )

    # A, en cualquier entrelazado, ya no es solicitante vivo de nada.
    filas_a = await _owner_rows(
        test_db_env,
        "SELECT state FROM job_requester WHERE user_id = :user_id",
        {"user_id": user_a},
    )
    assert all(fila["state"] == "cancelled" for fila in filas_a), filas_a
