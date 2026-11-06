"""`AcquisitionService.withdraw_request` contra PostgreSQL real (D-35, ADR-0005 §7).

`tests/unit/test_acquisition_withdraw.py` prueba la lógica de ramas con
dobles del store: no demuestra que el SQL de verdad -- el `UPDATE` de
`mark_requester_cancelled`, el `EXISTS` de `has_live_requesters`, los
`UPDATE` de `cancel_unclaimed_job`/`request_job_cancellation` -- escriba lo
que el ADR exige contra filas reales. Esta es la costura donde el proyecto
ha tenido casi todos sus fallos (`CLAUDE.md` del encargo); aquí se ejercita
con una base `melora_ci` de verdad, sin ningún doble.

Cubre, con filas sembradas a mano:

- Las tres ramas de la regla 3 de §7 (no reclamado / `downloading` /
  `validating`), cada una comprobando el estado final del job en la base, no
  solo el valor de retorno.
- La regla 1/2: si queda otro solicitante, el job no se toca y solo cambia
  la fila de quien se retira.
- El enmascaramiento de D-83: job inexistente, job ajeno y job ya retirado
  tienen que dar **el mismo** `WithdrawOutcome.NOTHING_TO_WITHDRAW`.
- El hueco cerrado en `mark_requester_cancelled` (revisión de código, M13):
  cancelar sobre un job `available` ya no marca nada (la descarga terminó
  bien), mientras que cancelar sobre un job `failed` sigue marcando de
  verdad (limpia el "te falló antes"). Las dos pruebas van juntas a
  propósito: solo las dos a la vez demuestran que la exclusión es de un
  estado, no de los tres terminales.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import JobState
from melora.acquisition.service import AcquisitionService, WithdrawOutcome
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
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-retirar-%'"
    )
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(
        test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-retirar-%'"
    )


def _service(test_db_env: Settings) -> AcquisitionService:
    # `max_active_requests_per_user=None`: estas pruebas ejercen
    # `withdraw_request`, que no toca la cuota (solo `ensure_playable` la
    # consulta); se deja explícito para no depender del valor por defecto.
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
    """Solo hace falta como clave ajena de `acquisition_job.track_id`
    (`NOT NULL`, `FOREIGN KEY ... ON DELETE CASCADE`, migración `0016`).
    `withdraw_request` no llama a `ensure_playable`, así que no hace falta
    `track_recording` aquí -- a diferencia de `test_acquisition_convergence.py`
    y `test_acquisition_withdraw_race.py`, que sí ejercitan E1.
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
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Retirar', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-retirar-{suffix}",
            "email": f"acq-retirar-{suffix}@example.test",
        },
    )
    return user_id


async def _insert_job(
    connection: AsyncConnection,
    *,
    track_id: uuid.UUID,
    state: str,
    asset_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """`asset_id` solo hace falta para sembrar un job `available`:
    `ck_acquisition_job_available_needs_asset` exige `resulting_asset_id` no
    nulo en ese estado, y `terminal_at` para que un `available` sembrado se
    parezca a uno real (mismo criterio que
    `test_acquisition_list_own_downloads.py::_insert_job`).
    """
    job_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO acquisition_job "
            "(id, track_id, variant_key, state, created_at, first_eligible_at, "
            " terminal_at, resulting_asset_id) "
            "VALUES (:id, :track_id, 'v1', :state, :now, :now, :terminal_at, :asset_id)"
        ),
        {
            "id": job_id,
            "track_id": track_id,
            "state": state,
            "now": datetime.now(timezone.utc),
            "terminal_at": datetime.now(timezone.utc) if asset_id is not None else None,
            "asset_id": asset_id,
        },
    )
    return job_id


async def _insert_asset(connection: AsyncConnection) -> uuid.UUID:
    """Un `audio_asset` `available` mínimo (mismo patrón que
    `test_acquisition_list_own_downloads.py::_insert_asset`).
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


async def _insert_requester(
    connection: AsyncConnection,
    *,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    state: str = "active",
) -> None:
    await connection.execute(
        text(
            "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
            "VALUES (:id, :job_id, :user_id, 'explicit_download', :state)"
        ),
        {"id": uuid.uuid4(), "job_id": job_id, "user_id": user_id, "state": state},
    )


async def _job_row(test_db_env: Settings, job_id: uuid.UUID) -> dict:
    rows = await _owner_rows(
        test_db_env,
        "SELECT state, cancel_requested, terminal_at FROM acquisition_job WHERE id = :id",
        {"id": job_id},
    )
    assert len(rows) == 1
    return rows[0]


async def _requester_state(
    test_db_env: Settings, *, job_id: uuid.UUID, user_id: uuid.UUID
) -> str | None:
    rows = await _owner_rows(
        test_db_env,
        "SELECT state FROM job_requester WHERE job_id = :job_id AND user_id = :user_id",
        {"job_id": job_id, "user_id": user_id},
    )
    return None if not rows else rows[0]["state"]


# --- Regla 3, rama "no reclamado": cancela de inmediato ---------------------


@pytest.mark.parametrize(
    "unclaimed_state",
    ["requested", "resolving", "queued", "awaiting_pick", "paused"],
)
async def test_ultimo_solicitante_de_job_no_reclamado_lo_cancela_de_inmediato(
    test_db_env: Settings, unclaimed_state: str
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id)
            user_id = await _insert_user(test_db_env, suffix=f"noreclamado-{unclaimed_state}")
            job_id = await _insert_job(connection, track_id=track_id, state=unclaimed_state)
            await _insert_requester(connection, job_id=job_id, user_id=user_id)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        outcome = await service.withdraw_request(job_id=job_id, user_id=user_id)
    finally:
        await service._engine.dispose()

    assert outcome is WithdrawOutcome.WITHDRAWN

    job_row = await _job_row(test_db_env, job_id)
    assert job_row["state"] == JobState.CANCELLED.value, job_row
    assert job_row["terminal_at"] is not None, "cancelar tiene que sellar terminal_at"
    assert job_row["cancel_requested"] is False, (
        "la rama 'no reclamado' cierra de golpe; no es la señal cooperativa"
    )

    eventos = await _owner_rows(
        test_db_env,
        "SELECT kind, from_state, to_state FROM job_event WHERE job_id = :job_id",
        {"job_id": job_id},
    )
    assert len(eventos) == 1
    assert eventos[0]["kind"] == "withdrawn_unclaimed"
    assert eventos[0]["from_state"] == unclaimed_state
    assert eventos[0]["to_state"] == JobState.CANCELLED.value


# --- Regla 3, rama `downloading`: solo la bandera cooperativa ---------------


async def test_ultimo_solicitante_de_job_downloading_solo_marca_cancel_requested(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id)
            user_id = await _insert_user(test_db_env, suffix="downloading")
            job_id = await _insert_job(connection, track_id=track_id, state="downloading")
            await _insert_requester(connection, job_id=job_id, user_id=user_id)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        outcome = await service.withdraw_request(job_id=job_id, user_id=user_id)
    finally:
        await service._engine.dispose()

    assert outcome is WithdrawOutcome.WITHDRAWN

    job_row = await _job_row(test_db_env, job_id)
    # El estado **sigue** siendo downloading: lo cierra el worker, que tiene
    # temporales que borrar antes de poder abortar en un punto de control.
    assert job_row["state"] == JobState.DOWNLOADING.value, job_row
    assert job_row["cancel_requested"] is True
    assert job_row["terminal_at"] is None, "no es terminal todavía"

    eventos = await _owner_rows(
        test_db_env,
        "SELECT kind, from_state, to_state FROM job_event WHERE job_id = :job_id",
        {"job_id": job_id},
    )
    assert len(eventos) == 1
    assert eventos[0]["kind"] == "withdrawn_cancel_requested"
    assert eventos[0]["from_state"] == "downloading"
    assert eventos[0]["to_state"] == "downloading"


# --- Regla 3, rama `validating`: no se toca nada en absoluto ----------------


async def test_ultimo_solicitante_de_job_validating_no_toca_el_job(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id)
            user_id = await _insert_user(test_db_env, suffix="validating")
            job_id = await _insert_job(connection, track_id=track_id, state="validating")
            await _insert_requester(connection, job_id=job_id, user_id=user_id)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        outcome = await service.withdraw_request(job_id=job_id, user_id=user_id)
    finally:
        await service._engine.dispose()

    assert outcome is WithdrawOutcome.WITHDRAWN

    job_row = await _job_row(test_db_env, job_id)
    # D-03: los bytes ya están, el asset beneficia a toda la pool. El job no
    # se toca en absoluto -- ni estado, ni cancel_requested, ni terminal_at.
    assert job_row["state"] == JobState.VALIDATING.value, job_row
    assert job_row["cancel_requested"] is False
    assert job_row["terminal_at"] is None

    # Deliberadamente sin evento: no hubo ninguna transición del job que
    # registrar.
    eventos = await _owner_rows(
        test_db_env, "SELECT 1 FROM job_event WHERE job_id = :job_id", {"job_id": job_id}
    )
    assert eventos == []

    # Pero la relación del usuario sí se cerró: es "mi" retirada, no la del job.
    assert await _requester_state(test_db_env, job_id=job_id, user_id=user_id) == "cancelled"


# --- Regla 1/2: si queda alguien más, el job sigue, solo cambia lo propio ---


async def test_si_queda_otro_solicitante_el_job_sigue_y_solo_se_cierra_lo_propio(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id)
            user_que_retira = await _insert_user(test_db_env, suffix="queretira")
            user_que_queda = await _insert_user(test_db_env, suffix="queseguir")
            job_id = await _insert_job(connection, track_id=track_id, state="queued")
            await _insert_requester(connection, job_id=job_id, user_id=user_que_retira)
            await _insert_requester(connection, job_id=job_id, user_id=user_que_queda)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        outcome = await service.withdraw_request(job_id=job_id, user_id=user_que_retira)
    finally:
        await service._engine.dispose()

    assert outcome is WithdrawOutcome.WITHDRAWN

    job_row = await _job_row(test_db_env, job_id)
    assert job_row["state"] == "queued", (
        "regla 2: queda alguien más, el job no se toca"
    )
    assert job_row["cancel_requested"] is False
    assert job_row["terminal_at"] is None

    assert await _requester_state(
        test_db_env, job_id=job_id, user_id=user_que_retira
    ) == "cancelled"
    assert await _requester_state(
        test_db_env, job_id=job_id, user_id=user_que_queda
    ) == "active", "regla 1: cancelar nunca toca la fila de otro solicitante"

    eventos = await _owner_rows(
        test_db_env, "SELECT 1 FROM job_event WHERE job_id = :job_id", {"job_id": job_id}
    )
    assert eventos == [], "nadie decidió nada del job: sin evento que registrar"


# --- D-83: enmascaramiento, contra SQL real --------------------------------


async def test_job_inexistente_devuelve_nothing_to_withdraw(test_db_env: Settings) -> None:
    user_id = await _insert_user(test_db_env, suffix="inexistente")

    service = _service(test_db_env)
    try:
        outcome = await service.withdraw_request(job_id=uuid.uuid4(), user_id=user_id)
    finally:
        await service._engine.dispose()

    assert outcome is WithdrawOutcome.NOTHING_TO_WITHDRAW


async def test_job_ajeno_devuelve_el_mismo_resultado_que_inexistente(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id)
            dueno = await _insert_user(test_db_env, suffix="dueno")
            ajeno = await _insert_user(test_db_env, suffix="ajeno")
            job_id = await _insert_job(connection, track_id=track_id, state="queued")
            await _insert_requester(connection, job_id=job_id, user_id=dueno)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        outcome = await service.withdraw_request(job_id=job_id, user_id=ajeno)
    finally:
        await service._engine.dispose()

    assert outcome is WithdrawOutcome.NOTHING_TO_WITHDRAW

    # D-83 no es solo el valor de retorno: el job real, ni su único
    # solicitante de verdad, no se tocaron por la petición de quien no tenía
    # relación con él.
    job_row = await _job_row(test_db_env, job_id)
    assert job_row["state"] == "queued"
    assert await _requester_state(test_db_env, job_id=job_id, user_id=dueno) == "active"


async def test_retirar_dos_veces_la_segunda_devuelve_nothing_to_withdraw(
    test_db_env: Settings,
) -> None:
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id)
            user_id = await _insert_user(test_db_env, suffix="dosveces")
            job_id = await _insert_job(connection, track_id=track_id, state="queued")
            await _insert_requester(connection, job_id=job_id, user_id=user_id)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        primera = await service.withdraw_request(job_id=job_id, user_id=user_id)
        segunda = await service.withdraw_request(job_id=job_id, user_id=user_id)
    finally:
        await service._engine.dispose()

    assert primera is WithdrawOutcome.WITHDRAWN
    assert segunda is WithdrawOutcome.NOTHING_TO_WITHDRAW, (
        "regla 4: repetir la retirada no hace nada la segunda vez, y da el "
        "mismo resultado observable que un job inexistente o ajeno"
    )

    # La segunda llamada no debe haber generado un segundo evento: ya estaba
    # cancelado y `cancel_unclaimed_job` no se volvió a ejecutar.
    eventos = await _owner_rows(
        test_db_env, "SELECT kind FROM job_event WHERE job_id = :job_id", {"job_id": job_id}
    )
    assert len(eventos) == 1, eventos


# --- `mark_requester_cancelled` y el job `available`: un solo estado -------
#
# El hueco que esto cierra (revisión de código, M13): nada escribe
# `RequesterState.FULFILLED` cuando el worker publica, así que el
# solicitante de un job que ya terminó bien seguía `active` para siempre.
# Antes de este arreglo, `mark_requester_cancelled` no miraba el estado del
# job y marcaba esa fila `cancelled` igualmente -- `withdraw_request` volvía
# `WITHDRAWN`, un "cancelado" sobre una descarga que ya está en la pool
# (D-03). El arreglo excluye **solo** `available`, no los tres terminales:
# `failed` sigue marcándose, porque es lo que de verdad limpia el "te falló
# antes" (`_FIND_PREVIOUS_FAILURE_SQL` filtra `jr.state <> 'cancelled'`) y
# permite volver a pedir la pista. La segunda prueba de abajo es la que
# impediría "mejorar" el arreglo excluyendo los tres: si alguien vuelve a
# añadir `failed` a la exclusión, esa prueba se pone en rojo.


async def test_cancelar_sobre_job_available_no_marca_nada(test_db_env: Settings) -> None:
    """Job `available` + solicitante `active`: cancelar no marca nada.

    La descarga ya terminó bien y su audio ya está en la pool; "cancelarla"
    sería afirmar algo que no pasó. `withdraw_request` tiene que devolver
    `NOTHING_TO_WITHDRAW`, y la fila del solicitante -- aunque siga `active`
    para siempre por el hueco que esto no cierra (ver `models.py::
    RequesterState`) -- no debe pasar a `cancelled`.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id)
            user_id = await _insert_user(test_db_env, suffix="available")
            asset_id = await _insert_asset(connection)
            job_id = await _insert_job(
                connection, track_id=track_id, state="available", asset_id=asset_id
            )
            await _insert_requester(connection, job_id=job_id, user_id=user_id)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        outcome = await service.withdraw_request(job_id=job_id, user_id=user_id)
    finally:
        await service._engine.dispose()

    assert outcome is WithdrawOutcome.NOTHING_TO_WITHDRAW, (
        "un job `available` ya terminó bien: cancelar no puede marcar nada"
    )

    # El job sigue `available` y la fila del solicitante sigue `active`: el
    # fix no toca ninguna de las dos, solo se niega a escribir `cancelled`.
    job_row = await _job_row(test_db_env, job_id)
    assert job_row["state"] == "available"
    assert await _requester_state(test_db_env, job_id=job_id, user_id=user_id) == "active"


async def test_cancelar_sobre_job_failed_si_marca_el_solicitante(
    test_db_env: Settings,
) -> None:
    """Contraprueba: job `failed` + solicitante `active` -- cancelar sí lo marca.

    Es el estado terminal donde retirar tiene un efecto real: limpia el "te
    falló antes" para que `find_previous_failure` deje de verlo (su SQL
    filtra `jr.state <> 'cancelled'`), permitiendo volver a pedir la misma
    variante. Sin esta prueba, un arreglo que excluyera los tres terminales
    en vez de solo `available` pasaría igual la prueba de arriba.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track(connection, artist_id)
            user_id = await _insert_user(test_db_env, suffix="failed")
            job_id = await _insert_job(connection, track_id=track_id, state="failed")
            await _insert_requester(connection, job_id=job_id, user_id=user_id)
    finally:
        await owner_engine.dispose()

    service = _service(test_db_env)
    try:
        outcome = await service.withdraw_request(job_id=job_id, user_id=user_id)
    finally:
        await service._engine.dispose()

    assert outcome is WithdrawOutcome.WITHDRAWN, (
        "un job `failed` sí tiene algo real que cancelar: limpiar el "
        "'te falló antes'"
    )

    job_row = await _job_row(test_db_env, job_id)
    assert job_row["state"] == "failed", "retirar un `failed` no reabre el job"
    assert (
        await _requester_state(test_db_env, job_id=job_id, user_id=user_id) == "cancelled"
    ), "a diferencia de `available`, aquí sí se marca -- es lo que limpia el fallo previo"
