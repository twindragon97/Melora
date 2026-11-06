"""Integración de la cadena completa de M13: pedir, reclamar, descargar,
publicar; supervivencia a reinicio (ADR-0005 §9); cancelación en vuelo.

**Qué mide esto.** El cableado real entre `AcquisitionService`,
`AcquisitionWorker` y `publish_audio` contra `melora_ci`: las transiciones de
estado del job, las filas que quedan en la base, el fichero aterrizando en el
layout direccionado por contenido, y la disponibilidad de la pista cambiando.

**Qué NO mide.** Ni la medición real de `ffprobe` ni la descarga real de
yt-dlp. `ffprobe` no está instalado en este host (solo en la imagen del
worker) -- se sustituye por un doble inyectado (`run_ffprobe`, igual patrón
que `clock`/`random_unit`/`audio_source`) que devuelve exactamente la forma
que se midió a mano sobre un fichero bueno. Su parseo real ya tiene pruebas
unitarias contra esa salida capturada (`test_acquisition_publication.py`). La
descarga de yt-dlp se verificó a mano aparte; aquí se sustituye por un doble
de `AudioSource` que escribe un fichero pequeño de verdad -- el contenido es
irrelevante (va inyectado), pero el `sha256` y el tamaño en bytes se calculan
de verdad sobre ese fichero, así que las aserciones sobre ellos son reales.

**La primera prueba nació en rojo y ya pasa en verde.** `store.create_job_if_absent`
creaba el job en `requested` (ADR-0005 §2) mientras `AcquisitionWorker` solo
reclama `queued` (`CLAIMABLE_STATES = {queued}`); nada en `src/` movía un job
recién creado de `requested` a `queued`, así que `test_cadena_completa_...`
-- que llama a `ensure_playable` de verdad y después a `run_once()` de
verdad, sin ningún `UPDATE` manual entre medias -- fallaba en
`assert claimed_something is True`. Esa prueba se escribió así a propósito
(sembrar el job directamente en `queued` habría tapado justo el hueco que
existía para encontrar) y fue la que destapó que la cadena estaba partida
entre la admisión (`ensure_playable`) y el worker: el job nace ahora en
`queued` (m13-download.md §2.2), con lo que la prueba reclama, descarga y
publica de punta a punta sin ningún atajo. Las pruebas 2 y 3 no dependían de
este hueco: parten de un job sembrado directamente en un estado legítimo
para *ese* escenario (`queued` para el reaper, `queued` para la cancelación),
que es el punto de entrada real del worker.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import store, worker as worker_module
from melora.acquisition.models import FailureClass, JobState, SchedulerOutcome
from melora.acquisition.service import AcquisitionService, EnsureOutcome, OnFailedPolicy
from melora.acquisition.settings import AcquisitionSettings, WorkerSettings
from melora.acquisition.models import RequesterOrigin
from melora.acquisition.worker import AcquiredAudio, AcquisitionWorker
from melora.catalog.availability import TrackAvailability, load_track_availability
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.providers.audio_source import AudioSourceError

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("unpaced_scheduler")]

#: Mismo conjunto que `test_acquisition_convergence.py`: la cola de admisión
#: depende del catálogo, y las tres pruebas de este fichero tocan
#: `audio_asset`/`track_asset` además.
_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)

#: La salida de `ffprobe` medida a mano sobre un fichero bueno (dada en el
#: encargo), convertida al JSON que `_metadata_argv`/`_parse_metadata` esperan.
_FFPROBE_METADATA_JSON = json.dumps(
    {
        "streams": [{"codec_name": "opus", "sample_rate": "48000", "channels": 2}],
        "format": {
            "format_name": "matroska,webm",
            "duration": "149.181000",
            "size": "2332762",
            "bit_rate": "125097",
        },
    }
)

#: `round(149.181 * 1000)`: tiene que coincidir con `duration` de arriba, o
#: `_validate_duration` tumba la publicación por "duración no corresponde".
_EXPECTED_DURATION_MS = 149_181


async def _fake_ffprobe_runner(argv: Sequence[str]) -> tuple[int, bytes, bytes]:
    """Doble de `FfprobeRunner`: responde a las tres invocaciones que hace
    `probe_audio` (conteo de streams de vídeo, conteo de streams de audio,
    metadatos JSON), por la forma del `argv` real de `publication.py`.
    """
    if "json" in argv:
        return 0, _FFPROBE_METADATA_JSON.encode("utf-8"), b""
    if "v" in argv:
        # `-select_streams v`: ningún stream de vídeo, cero líneas.
        return 0, b"", b""
    if "a" in argv:
        # `-select_streams a`: exactamente un stream de audio, índice 0.
        return 0, b"0\n", b""
    raise AssertionError(f"ffprobe invocado con un argv inesperado: {argv}")


class _FileWritingAudioSource:
    """Doble de `AudioSource`: escribe un fichero pequeño de verdad en
    `request.destination_dir`. El contenido es irrelevante para la medición
    (va inyectado vía `run_ffprobe`), pero el `sha256`/tamaño que calcula
    `publish_audio` sobre él son reales -- por eso la prueba puede comprobarlos.
    """

    def __init__(self, *, content: bytes, delay_seconds: float = 0.0) -> None:
        self._content = content
        self._delay_seconds = delay_seconds
        self.acquire_calls = 0

    async def probe(self, video_id: str) -> Any:  # pragma: no cover - no usado aquí
        raise NotImplementedError

    async def acquire(self, request: Any, on_progress: Any = None) -> AcquiredAudio:
        self.acquire_calls += 1
        if self._delay_seconds:
            await asyncio.sleep(self._delay_seconds)
        request.destination_dir.mkdir(parents=True, exist_ok=True)
        file_path = request.destination_dir / f"{request.video_id}.webm"
        file_path.write_bytes(self._content)
        return AcquiredAudio(file_path=file_path)


class _FailOnceThenWriteAudioSource:
    """Doble de `AudioSource` para H1: falla con un `failure_class` no
    reintentable en la primera llamada (el job llega a `failed`) y escribe un
    fichero de verdad en la segunda (tras el "Try again" explícito).
    """

    def __init__(
        self,
        *,
        content: bytes,
        failure_class: FailureClass,
        scheduler_outcome: SchedulerOutcome = SchedulerOutcome.NEUTRAL,
    ) -> None:
        self._scheduler_outcome = scheduler_outcome
        self._content = content
        self._failure_class = failure_class
        self.acquire_calls = 0

    async def probe(self, video_id: str) -> Any:  # pragma: no cover - no usado aquí
        raise NotImplementedError

    async def acquire(self, request: Any, on_progress: Any = None) -> AcquiredAudio:
        self.acquire_calls += 1
        if self.acquire_calls == 1:
            raise AudioSourceError(
                "video no encontrado",
                failure_class=self._failure_class,
                scheduler_outcome=self._scheduler_outcome,
            )
        request.destination_dir.mkdir(parents=True, exist_ok=True)
        file_path = request.destination_dir / f"{request.video_id}.webm"
        file_path.write_bytes(self._content)
        return AcquiredAudio(file_path=file_path)


class _NeverCalledAudioSource:
    """Para las pruebas del reaper: si algo llega a llamar a `acquire`, el
    reaper dejó de ser "no descarga nada" y la prueba tiene que gritarlo.
    """

    async def probe(self, video_id: str) -> Any:  # pragma: no cover
        raise AssertionError("no debería llamarse: el reaper no hace probe")

    async def acquire(self, request: Any, on_progress: Any = None) -> AcquiredAudio:
        raise AssertionError("no debería llamarse: el reaper no descarga nada")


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
    await _owner_execute(test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-worker-%'")
    yield
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "DELETE FROM app_user WHERE username LIKE 'acq-worker-%'")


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


async def _insert_track_with_recording(
    connection: AsyncConnection,
    artist_id: uuid.UUID,
    *,
    variant_key: str,
    video_id: str,
    duration_ms: int = _EXPECTED_DURATION_MS,
) -> uuid.UUID:
    """Pista con identidad **confirmada** (E1): `track_recording` es
    obligatoria, el worker saca `video_id` de ahí (`_load_job_input` ->
    `matching_store.confirmed_identity_of`).
    """
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track "
            "(id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
            " version_type, explicitness, version_label, is_official_audio, "
            " variant_key, normalizer_version, created_at) "
            "VALUES (:id, 'T', 't', :artist_id, :duration_ms, 'original', 'explicit', '', "
            " true, :variant_key, 1, :now)"
        ),
        {
            "id": track_id,
            "artist_id": artist_id,
            "variant_key": variant_key,
            "duration_ms": duration_ms,
            "now": datetime.now(timezone.utc),
        },
    )
    await connection.execute(
        text(
            "INSERT INTO track_recording (id, track_id, video_id, confidence) "
            "VALUES (:id, :track_id, :video_id, 'asserted')"
        ),
        {"id": uuid.uuid4(), "track_id": track_id, "video_id": video_id},
    )
    return track_id


async def _insert_queued_job(
    connection: AsyncConnection, *, track_id: uuid.UUID, variant_key: str
) -> uuid.UUID:
    """Siembra un `acquisition_job` directamente en `queued`: el punto de
    entrada real del worker para las pruebas 2 y 3, que no dependen de cómo un
    job llega a `queued` (eso es la prueba 1, deliberadamente en rojo).
    """
    job_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
            "VALUES (:id, :track_id, :variant_key, 'queued')"
        ),
        {"id": job_id, "track_id": track_id, "variant_key": variant_key},
    )
    # Desde S3a la reclamación es `melora_claim_jobs` (ADR-0028 §2.3): sólo
    # reclama jobs con un solicitante `active`, y a ese solicitante le cobra.
    user_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO app_user (id, username, email, display_name, password_hash, "
            "role, status, created_at, updated_at, subject_digest, digest_key_version) "
            "VALUES (:id, :username, :email, 'Worker Chain', "
            "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
            "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)"
        ),
        {
            "id": user_id,
            "username": f"acq-job-{user_id.hex[:12]}",
            "email": f"acq-job-{user_id.hex[:12]}@example.test",
        },
    )
    await connection.execute(
        text(
            "INSERT INTO job_requester (id, job_id, user_id, origin, state, requested_at) "
            "VALUES (:id, :job_id, :user_id, 'explicit_download', 'active', now())"
        ),
        {"id": uuid.uuid4(), "job_id": job_id, "user_id": user_id},
    )
    return job_id


async def _insert_user(settings: Settings, *, suffix: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Worker Chain', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {
            "id": user_id,
            "username": f"acq-worker-{suffix}",
            "email": f"acq-worker-{suffix}@example.test",
        },
    )
    return user_id


# ---------------------------------------------------------------------------
# 1) La cadena completa -- nació en rojo, ya pasa en verde (ver el docstring).
# ---------------------------------------------------------------------------


async def test_cadena_completa_pedir_reclamar_descargar_publicar(
    test_db_env: Settings, tmp_path: Path
) -> None:
    """Pedir -> reclamar -> descargar -> publicar -> la pista queda
    disponible, con `AcquisitionService` y `AcquisitionWorker` reales y sin
    ningún `UPDATE` manual de estado entre medias.

    **Nació roja y hoy pasa en verde.** Cuando se escribió, `ensure_playable`
    dejaba el job en `requested` (ADR-0005 §2) y `AcquisitionWorker.run_once()`
    solo reclama `queued` (`CLAIMABLE_STATES`); nada en `src/` movía un job
    recién creado de `requested` a `queued` -- el hueco de "pick de fuente"
    (E4) -- así que `assert claimed_something is True` fallaba. Esa caída fue
    la que destapó que la cadena estaba partida entre la admisión y el
    worker. Ahora el job nace en `queued` (m13-download.md §2.2), la
    transición existe y la prueba pasa de punta a punta. Mutación que esto
    detecta: que el worker reclame un job equivocado, que la publicación no
    enlace el asset correcto, o que el fichero no acabe en su ruta final
    antes de que la fila diga `available`.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track_with_recording(
                connection, artist_id, variant_key="v1", video_id="video-chain-1"
            )
    finally:
        await owner_engine.dispose()

    user_id = await _insert_user(test_db_env, suffix="chain")

    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    service = AcquisitionService(
        engine=app_engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
    )
    try:
        ensured = await service.ensure_playable(
            track_id=track_id,
            variant_key="v1",
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
    finally:
        await app_engine.dispose()

    assert ensured.outcome is EnsureOutcome.ACCEPTED
    assert ensured.job_state is JobState.QUEUED
    job_id = ensured.job_id
    assert job_id is not None

    media_root = tmp_path / "media"
    tmp_jobs_root = tmp_path / "jobs"
    content = os.urandom(512)
    audio_source = _FileWritingAudioSource(content=content)

    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    acquisition_worker = AcquisitionWorker(
        engine=worker_engine,
        audio_source=audio_source,
        settings=WorkerSettings(),
        tmp_jobs_root=tmp_jobs_root,
        run_ffprobe=_fake_ffprobe_runner,
        media_root=media_root,
    )
    try:
        claimed_something = await acquisition_worker.run_once()

        # Punto de la verdad: el job nace en `queued` (m13-download.md §2.2),
        # así que el worker lo reclama en esta misma llamada. Si esto vuelve
        # a dar `False`, es la transición `requested` -> `queued` la que se
        # rompió, no un detalle de esta prueba.
        assert claimed_something is True, (
            "el worker no reclamó nada: el job no llegó a 'queued' "
            "(ver el docstring del módulo -- la admisión debe dejarlo ahí "
            "para que el worker lo reclame)"
        )

        expected_sha256 = hashlib.sha256(content).hexdigest()

        filas_job = await _owner_rows(
            test_db_env,
            "SELECT state, resulting_asset_id FROM acquisition_job WHERE id = :id",
            {"id": job_id},
        )
        assert len(filas_job) == 1
        assert filas_job[0]["state"] == "available"
        asset_id = filas_job[0]["resulting_asset_id"]
        assert asset_id is not None

        filas_asset = await _owner_rows(
            test_db_env,
            "SELECT content_sha256, byte_size, container, codec, sample_rate_hz, "
            "channels, bitrate_bps, duration_ms_measured, state "
            "FROM audio_asset WHERE id = :id",
            {"id": asset_id},
        )
        assert len(filas_asset) == 1
        fila_asset = filas_asset[0]
        assert fila_asset["content_sha256"] == expected_sha256
        assert fila_asset["byte_size"] == len(content)
        assert fila_asset["container"] == "webm"
        assert fila_asset["codec"] == "opus"
        assert fila_asset["sample_rate_hz"] == 48000
        assert fila_asset["channels"] == 2
        assert fila_asset["bitrate_bps"] == 125097
        assert fila_asset["duration_ms_measured"] == _EXPECTED_DURATION_MS
        assert fila_asset["state"] == "available"

        filas_track_asset = await _owner_rows(
            test_db_env,
            "SELECT asset_id, is_primary FROM track_asset WHERE track_id = :track_id",
            {"track_id": track_id},
        )
        assert len(filas_track_asset) == 1
        assert filas_track_asset[0]["asset_id"] == asset_id
        assert filas_track_asset[0]["is_primary"] is True

        final_path = (
            media_root / expected_sha256[0:2] / expected_sha256[2:4] / f"{expected_sha256}.webm"
        )
        assert final_path.exists(), f"el fichero publicado no está en {final_path}"
        assert final_path.read_bytes() == content

        job_tmp_dir = tmp_jobs_root / str(job_id)
        assert not job_tmp_dir.exists(), "el temporal del job tendría que haberse borrado"

        availability_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
        try:
            async with availability_engine.connect() as connection:
                availability = await load_track_availability(connection, [track_id])
        finally:
            await availability_engine.dispose()
        assert availability[track_id] is TrackAvailability.AVAILABLE
    finally:
        await worker_engine.dispose()


# ---------------------------------------------------------------------------
# 2) Supervivencia a un reinicio -- ADR-0005 §9, el gate que Downtify no hace.
# ---------------------------------------------------------------------------


async def test_reaper_recupera_lease_vencido_y_envenena_tras_el_tope(
    test_db_env: Settings, tmp_path: Path
) -> None:
    """Dos caminos del reaper, en secuencia para que no compitan por el mismo
    `SELECT ... FOR UPDATE SKIP LOCKED` (solo hay un job `queued` vivo a la
    vez en cada mitad de la prueba):

    1. Lease vencido, tope no superado: vuelve a `queued`, `attempts` sube,
       `next_attempt_at` queda en el futuro, y el temporal del job se borra.
    2. Lease vencido con `max_lease_recoveries=0`: se envenena al primer
       vencimiento (`lease_recoveries_after=1 > 0`), termina en `failed` con
       `failure_class='poison'`, y su temporal también se borra.

    Mutación que esto detecta: que el reaper no incremente `attempts` o dejé
    `next_attempt_at` en el pasado/`NULL`, que compare el tope con `>=` en vez
    de `>` (o al revés, nunca envenenando), o que no borre el temporal al
    recuperar.
    """
    tmp_jobs_root = tmp_path / "jobs"
    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        now = datetime.now(timezone.utc)

        # --- Camino normal: requeue, sin envenenar -------------------------
        owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
        try:
            async with owner_engine.begin() as connection:
                artist_id = await _insert_artist(connection)
                track_requeue_id = await _insert_track_with_recording(
                    connection, artist_id, variant_key="requeue", video_id="video-requeue"
                )
                job_requeue_id = await _insert_queued_job(
                    connection, track_id=track_requeue_id, variant_key="requeue"
                )
        finally:
            await owner_engine.dispose()

        claimed_requeue = await worker_module._claim_next_job(
            worker_engine, worker_id="reaper-test", lease_ttl=timedelta(seconds=120)
        )
        assert claimed_requeue is not None
        assert claimed_requeue.id == job_requeue_id

        requeue_job_dir = worker_module.attempt_tmp_dir(tmp_jobs_root, job_requeue_id, claimed_requeue.attempt_no)
        requeue_job_dir.mkdir(parents=True)
        (requeue_job_dir / "partial.webm").write_bytes(b"incompleto")

        # `melora_worker` ya no escribe la lease (0038): el vencimiento artificial
        # lo pone el propietario.
        await _owner_execute(
            test_db_env,
            "UPDATE acquisition_job SET lease_expires_at = now() - interval '1 second' WHERE id = :id",
            {"id": job_requeue_id},
        )

        worker_normal = AcquisitionWorker(
            engine=worker_engine,
            audio_source=_NeverCalledAudioSource(),
            settings=WorkerSettings(max_lease_recoveries=3),
            tmp_jobs_root=tmp_jobs_root,
            random_unit=lambda: 0.5,
        )
        recovered_normal = await worker_normal.reap_expired_leases()
        assert recovered_normal == 1
        assert not requeue_job_dir.exists(), "el reaper tiene que borrar el temporal recuperado"

        # --- Camino envenenado: tope agotado al primer vencimiento ---------
        owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
        try:
            async with owner_engine.begin() as connection:
                track_poison_id = await _insert_track_with_recording(
                    connection, artist_id, variant_key="poison", video_id="video-poison"
                )
                job_poison_id = await _insert_queued_job(
                    connection, track_id=track_poison_id, variant_key="poison"
                )
        finally:
            await owner_engine.dispose()

        claimed_poison = await worker_module._claim_next_job(
            worker_engine, worker_id="reaper-test", lease_ttl=timedelta(seconds=120)
        )
        assert claimed_poison is not None
        assert claimed_poison.id == job_poison_id

        poison_job_dir = worker_module.attempt_tmp_dir(tmp_jobs_root, job_poison_id, claimed_poison.attempt_no)
        poison_job_dir.mkdir(parents=True)
        (poison_job_dir / "partial.webm").write_bytes(b"incompleto")

        await _owner_execute(
            test_db_env,
            "UPDATE acquisition_job SET lease_expires_at = now() - interval '1 second' WHERE id = :id",
            {"id": job_poison_id},
        )

        worker_poison = AcquisitionWorker(
            engine=worker_engine,
            audio_source=_NeverCalledAudioSource(),
            settings=WorkerSettings(max_lease_recoveries=0),
            tmp_jobs_root=tmp_jobs_root,
            random_unit=lambda: 0.5,
        )
        recovered_poison = await worker_poison.reap_expired_leases()
        assert recovered_poison == 1
        assert not poison_job_dir.exists(), "el reaper tiene que borrar el temporal también al envenenar"
    finally:
        await worker_engine.dispose()

    filas = await _owner_rows(
        test_db_env,
        "SELECT id, state, attempts, next_attempt_at, failure_class, locked_by, "
        "lease_expires_at FROM acquisition_job WHERE id IN (:a, :b)",
        {"a": job_requeue_id, "b": job_poison_id},
    )
    por_id = {fila["id"]: fila for fila in filas}

    requeue = por_id[job_requeue_id]
    assert requeue["state"] == "queued"
    assert requeue["attempts"] == 1
    assert requeue["next_attempt_at"] is not None
    assert requeue["next_attempt_at"] > now
    assert requeue["locked_by"] is None
    assert requeue["lease_expires_at"] is None

    poison = por_id[job_poison_id]
    assert poison["state"] == "failed"
    assert poison["failure_class"] == "poison"
    assert poison["locked_by"] is None
    assert poison["lease_expires_at"] is None

    # L1: el reaper cierra el intento del worker muerto en la misma transaccion.
    intentos = await _owner_rows(
        test_db_env,
        "SELECT job_id, ended_at, error_class FROM job_attempt WHERE job_id IN (:a, :b)",
        {"a": job_requeue_id, "b": job_poison_id},
    )
    cerrados = {fila["job_id"]: fila for fila in intentos}
    assert cerrados[job_requeue_id]["ended_at"] is not None
    assert cerrados[job_requeue_id]["error_class"] == "transient"
    assert cerrados[job_poison_id]["ended_at"] is not None
    assert cerrados[job_poison_id]["error_class"] == "poison"


# ---------------------------------------------------------------------------
# 3) Cancelación en vuelo.
# ---------------------------------------------------------------------------


async def test_cancelacion_en_vuelo_aborta_borra_temporal_y_nunca_queda_available(
    test_db_env: Settings, tmp_path: Path
) -> None:
    """D-35/ADR-0005 §7.4: `cancel_requested = true` mientras `acquire` está
    en curso -- el worker aborta en el punto de control posterior a la
    descarga, borra el temporal y cierra como `cancelled`. Nunca `available`.

    El job se siembra directamente en `queued` (ver el docstring del módulo):
    esta prueba no depende del hueco de la prueba 1.

    Mutación que esto detecta: que el segundo punto de control
    (`_is_cancel_requested` tras `acquire`) desaparezca -- el job acabaría
    `available` pese a la cancelación --, o que el temporal no se borre.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track_with_recording(
                connection, artist_id, variant_key="cancel", video_id="video-cancel"
            )
            job_id = await _insert_queued_job(connection, track_id=track_id, variant_key="cancel")
    finally:
        await owner_engine.dispose()

    media_root = tmp_path / "media"
    tmp_jobs_root = tmp_path / "jobs"
    # `delay_seconds` da margen a que la escritura de `cancel_requested` (en
    # una conexión aparte) llegue antes de que `acquire` devuelva el control.
    audio_source = _FileWritingAudioSource(content=os.urandom(64), delay_seconds=0.3)

    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)

    async def _request_cancel_mid_flight() -> None:
        await asyncio.sleep(0.1)
        await _owner_execute(
            test_db_env,
            "UPDATE acquisition_job SET cancel_requested = true WHERE id = :id",
            {"id": job_id},
        )

    acquisition_worker = AcquisitionWorker(
        engine=worker_engine,
        audio_source=audio_source,
        settings=WorkerSettings(),
        tmp_jobs_root=tmp_jobs_root,
        run_ffprobe=_fake_ffprobe_runner,
        media_root=media_root,
    )
    try:
        claimed_something, _ = await asyncio.gather(
            acquisition_worker.run_once(), _request_cancel_mid_flight()
        )
    finally:
        await worker_engine.dispose()

    assert claimed_something is True
    assert audio_source.acquire_calls == 1, "la descarga sí tuvo que empezar antes de cancelar"

    filas = await _owner_rows(
        test_db_env,
        "SELECT state, resulting_asset_id FROM acquisition_job WHERE id = :id",
        {"id": job_id},
    )
    assert len(filas) == 1
    assert filas[0]["state"] == "cancelled"
    assert filas[0]["state"] != "available"
    assert filas[0]["resulting_asset_id"] is None

    assert not (tmp_jobs_root / str(job_id)).exists(), "el temporal tiene que borrarse al cancelar"


# ---------------------------------------------------------------------------
# 4) H1 -- el "Try again" tras un fallo no puede chocar con el historial.
# ---------------------------------------------------------------------------


async def test_reintento_explicito_tras_fallo_no_colisiona_el_ordinal_del_intento(
    test_db_env: Settings, tmp_path: Path
) -> None:
    """Reproduce exactamente la secuencia de H1: job -> falla (no reintentable,
    a `failed` en un solo intento) -> "Try again" explícito
    (`ensure_playable(on_failed=RETRY)`, que resetea `attempts` a 0 pero deja
    las filas de `job_attempt` tal cual) -> el worker lo reclama otra vez.

    Antes del arreglo, `attempt_no` salía de `acquisition_job.attempts + 1`:
    tras el reset a 0, el segundo intento recalculaba `attempt_no=1` -- el
    mismo que ya existía en `job_attempt` del primer intento -- y
    `ux_job_attempt_no_per_job` (migración `0016`) lo rechazaba con
    `UniqueViolationError`, dejando el job varado `downloading`. Esta prueba
    pasa sin esa excepción (si `run_once()` la propagara, la prueba fallaría
    aquí mismo) y comprueba además que el historial quedó con el ordinal
    correcto, no sólo que "no explotó".
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track_with_recording(
                connection, artist_id, variant_key="retry-explicito", video_id="video-retry"
            )
    finally:
        await owner_engine.dispose()

    user_id = await _insert_user(test_db_env, suffix="retry")

    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    service = AcquisitionService(
        engine=app_engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
    )
    try:
        ensured = await service.ensure_playable(
            track_id=track_id,
            variant_key="retry-explicito",
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
        assert ensured.outcome is EnsureOutcome.ACCEPTED
        job_id = ensured.job_id
        assert job_id is not None

        media_root = tmp_path / "media"
        tmp_jobs_root = tmp_path / "jobs"
        content = os.urandom(256)
        audio_source = _FailOnceThenWriteAudioSource(
            content=content, failure_class=FailureClass.NOT_FOUND
        )

        worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
        acquisition_worker = AcquisitionWorker(
            engine=worker_engine,
            audio_source=audio_source,
            settings=WorkerSettings(),
            tmp_jobs_root=tmp_jobs_root,
            run_ffprobe=_fake_ffprobe_runner,
            media_root=media_root,
        )
        try:
            # --- Primer intento: falla con una clase no reintentable (ADR-0005
            # §8, `NOT_FOUND` no está en `RETRYABLE_FAILURES`) -> directo a
            # `failed` en un único intento, sin gastar reintentos de por medio.
            claimed_first = await acquisition_worker.run_once()
            assert claimed_first is True
            assert audio_source.acquire_calls == 1

            filas_tras_fallo = await _owner_rows(
                test_db_env,
                "SELECT state, attempts FROM acquisition_job WHERE id = :id",
                {"id": job_id},
            )
            assert filas_tras_fallo[0]["state"] == "failed"

            # --- "Try again": mismo job, `attempts` vuelve a 0 (ADR-0005 §8),
            # pero `job_attempt` conserva la fila del intento fallido.
            ensured_retry = await service.ensure_playable(
                track_id=track_id,
                variant_key="retry-explicito",
                user_id=user_id,
                origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
                on_failed=OnFailedPolicy.RETRY,
            )
            assert ensured_retry.outcome is EnsureOutcome.ACCEPTED
            assert ensured_retry.job_id == job_id

            filas_tras_retry = await _owner_rows(
                test_db_env,
                "SELECT state, attempts FROM acquisition_job WHERE id = :id",
                {"id": job_id},
            )
            assert filas_tras_retry[0]["state"] == "queued"
            assert filas_tras_retry[0]["attempts"] == 0

            # --- Segundo intento: el worker lo reclama otra vez. Punto de la
            # verdad de H1 -- si `attempt_no` siguiera saliendo de `attempts
            # + 1` (que acaba de resetearse a 0), esto chocaría con la fila
            # `attempt_no=1` que ya existe y `run_once()` propagaría la
            # excepción sin clasificar.
            claimed_second = await acquisition_worker.run_once()
            assert claimed_second is True
            assert audio_source.acquire_calls == 2
        finally:
            await worker_engine.dispose()
    finally:
        await app_engine.dispose()

    filas_finales = await _owner_rows(
        test_db_env,
        "SELECT state FROM acquisition_job WHERE id = :id",
        {"id": job_id},
    )
    assert filas_finales[0]["state"] == "available", (
        "el segundo intento tenía que publicar la pista -- si se quedó en "
        "otro estado, algo (no necesariamente H1) rompió el camino feliz"
    )

    filas_intentos = await _owner_rows(
        test_db_env,
        "SELECT attempt_no, error_class FROM job_attempt WHERE job_id = :job_id "
        "ORDER BY attempt_no",
        {"job_id": job_id},
    )
    assert [fila["attempt_no"] for fila in filas_intentos] == [1, 2], (
        "el historial tiene que tener exactamente dos intentos, con "
        "ordinales consecutivos y sin colisión"
    )
    assert filas_intentos[0]["error_class"] == "not_found"
    assert filas_intentos[1]["error_class"] is None


# ---------------------------------------------------------------------------
# 4.5) H-4 -- el fencing de lease lo impone PostgreSQL de verdad.
#
# El doble unitario (`test_acquisition_worker.py::_RecordingConnection`)
# decide si simula una sentencia fenced por **identidad del objeto** `text()`
# de producción, nunca por su contenido -- medido por mutación, un `WHERE`
# debilitado (p. ej. quitar "AND state = 'downloading'" y dejar intacto
# "locked_by = :worker_id") no cambia esa clasificación, así que ningún doble
# puede delatar esa mutación por construcción. Aquí no hay doble: se siembra
# el job `downloading` con `locked_by` de **otro** worker directamente en
# `melora_ci` y es PostgreSQL real quien decide si el `UPDATE` encuentra la
# fila.
# ---------------------------------------------------------------------------


async def test_fencing_en_mark_failed_lo_impone_postgres_de_verdad(
    test_db_env: Settings, tmp_path: Path
) -> None:
    """`_MARK_FAILED_BY_WORKER_SQL` contra PostgreSQL real: un worker con el
    lease ya perdido (H-5 -- zombi: su propia corrutina de `_run_attempt`
    sigue viva, pero el reaper ya le quitó el job) no debe poder cerrar un
    intento que ya no es suyo. Se llama a `_finish_failure` directamente
    (como ya hace este fichero con `_claim_next_job`/`reap_expired_leases`
    más arriba): `run_once()` no llegaría a este job porque ya no está
    `queued`, así que invocar el método interno es el único punto de entrada
    real para este escenario.
    """
    locked_by_other = "otro-worker-vivo"
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track_with_recording(
                connection, artist_id, variant_key="fencing-failed", video_id="video-fencing-failed"
            )
            job_id = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state, locked_by) "
                    "VALUES (:id, :track_id, :variant_key, 'downloading', :locked_by)"
                ),
                {
                    "id": job_id,
                    "track_id": track_id,
                    "variant_key": "fencing-failed",
                    "locked_by": locked_by_other,
                },
            )
            await connection.execute(
                text(
                    "INSERT INTO job_attempt (id, job_id, attempt_no, worker_id) "
                    "VALUES (:id, :job_id, 1, :worker_id)"
                ),
                {"id": uuid.uuid4(), "job_id": job_id, "worker_id": locked_by_other},
            )
    finally:
        await owner_engine.dispose()

    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        # `worker_id` deliberadamente distinto del `locked_by` ya sembrado:
        # este worker cree seguir siendo dueño del intento, pero el lease ya
        # es de otro.
        acquisition_worker = AcquisitionWorker(
            engine=worker_engine,
            audio_source=_NeverCalledAudioSource(),
            settings=WorkerSettings(),
            tmp_jobs_root=tmp_path / "jobs",
            worker_id="worker-zombi",
        )
        claimed = worker_module.ClaimedJob(
            id=job_id, track_id=track_id, variant_key="fencing-failed", attempts=0, attempt_no=1
        )
        # Desde S3c el informe va primero y Postgres responde `MLR02` (el job
        # es de otro worker): el cierre no escribe nada.
        with pytest.raises(worker_module.AttemptLostError):
            await acquisition_worker._finish_failure(
                claimed,
                attempt_no=1,
                failure_class=FailureClass.VALIDATION,
                failure_reason="motivo de prueba, nunca se persiste",
            )
    finally:
        await worker_engine.dispose()

    filas_job = await _owner_rows(
        test_db_env,
        "SELECT state, locked_by, failure_class FROM acquisition_job WHERE id = :id",
        {"id": job_id},
    )
    assert filas_job[0]["state"] == "downloading", (
        "el fencing real de Postgres tiene que impedir el cierre: el job "
        "sigue siendo del otro worker"
    )
    assert filas_job[0]["locked_by"] == locked_by_other
    assert filas_job[0]["failure_class"] is None

    filas_attempt = await _owner_rows(
        test_db_env,
        "SELECT ended_at FROM job_attempt WHERE job_id = :job_id AND attempt_no = 1",
        {"job_id": job_id},
    )
    assert filas_attempt[0]["ended_at"] is None, (
        "no se debe cerrar un intento que ya no es nuestro"
    )


@pytest.mark.parametrize("closing", ["terminal", "retry", "cancelled"])
async def test_cierre_con_attempt_no_que_ya_no_es_el_abierto_no_toca_el_job(
    test_db_env: Settings, tmp_path: Path, closing: str
) -> None:
    """S3b1 (I19): el job es de este worker y sigue `downloading`, pero el
    intento 1 que este slot quiere cerrar ya está cerrado y el abierto es el 2.
    Ningun cierre del worker (terminal, reintento, cancelacion) puede afectar
    al job ni cerrar el intento 2."""
    worker_id = "worker-slot-viejo"
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track_with_recording(
                connection, artist_id, variant_key="attempt-viejo", video_id="video-attempt-viejo"
            )
            job_id = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state, locked_by) "
                    "VALUES (:id, :track_id, 'attempt-viejo', 'downloading', :locked_by)"
                ),
                {"id": job_id, "track_id": track_id, "locked_by": worker_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO job_attempt (id, job_id, attempt_no, worker_id, ended_at) "
                    "VALUES (:id, :job_id, 1, :worker_id, now())"
                ),
                {"id": uuid.uuid4(), "job_id": job_id, "worker_id": worker_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO job_attempt (id, job_id, attempt_no, worker_id) "
                    "VALUES (:id, :job_id, 2, :worker_id)"
                ),
                {"id": uuid.uuid4(), "job_id": job_id, "worker_id": worker_id},
            )
    finally:
        await owner_engine.dispose()

    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        acquisition_worker = AcquisitionWorker(
            engine=worker_engine,
            audio_source=_NeverCalledAudioSource(),
            settings=WorkerSettings(),
            tmp_jobs_root=tmp_path / "jobs",
            worker_id=worker_id,
            random_unit=lambda: 0.5,
        )
        claimed = worker_module.ClaimedJob(
            id=job_id, track_id=track_id, variant_key="attempt-viejo", attempts=0, attempt_no=1
        )
        # Desde S3c el informe va primero y Postgres responde `MLR02` (intento 1
        # ya cerrado): el cierre no escribe nada.
        with pytest.raises(worker_module.AttemptLostError):
            if closing == "cancelled":
                await acquisition_worker._finish_cancelled(claimed, attempt_no=1)
            else:
                await acquisition_worker._finish_failure(
                    claimed,
                    attempt_no=1,
                    failure_class=(
                        FailureClass.VALIDATION
                        if closing == "terminal"
                        else FailureClass.TRANSIENT
                    ),
                    failure_reason="motivo de prueba",
                )
    finally:
        await worker_engine.dispose()

    job = (
        await _owner_rows(
            test_db_env,
            "SELECT state, locked_by FROM acquisition_job WHERE id = :id",
            {"id": job_id},
        )
    )[0]
    assert job["state"] == "downloading"
    assert job["locked_by"] == worker_id
    abierto = await _owner_rows(
        test_db_env,
        "SELECT ended_at FROM job_attempt WHERE job_id = :id AND attempt_no = 2",
        {"id": job_id},
    )
    assert abierto[0]["ended_at"] is None


# ---------------------------------------------------------------------------
# 5) M2 -- las tres rutas de reencolado dejan el progreso limpio (D-37).
# ---------------------------------------------------------------------------


async def test_las_tres_rutas_de_reencolado_limpian_el_progreso(
    test_db_env: Settings,
) -> None:
    """Antes del arreglo, sólo `store.retry_failed_job` limpiaba
    `bytes_done`/`bytes_total`/`progress_updated_at`; las otras dos rutas
    (`store.retry_job_after_transient_failure`, usada por el reintento
    automático tras un fallo reintentable, y `store.requeue_job_after_lease_expiry`,
    usada por el reaper) dejaban el progreso del intento muerto en la fila --
    exactamente el dato que D-37 prohíbe. Se siembra un job "sucio" por cada
    ruta y se llama a la función de `store.py` directamente contra
    PostgreSQL real.
    """
    dirty_now = datetime.now(timezone.utc)

    retrying_worker_id = "worker-progreso-transient"

    async def _seed_dirty_job(
        connection: AsyncConnection,
        *,
        artist_id: uuid.UUID,
        variant_key: str,
        state: str,
        locked_by: str | None = None,
    ) -> uuid.UUID:
        track_id = await _insert_track_with_recording(
            connection,
            artist_id,
            variant_key=variant_key,
            video_id=f"video-{variant_key}",
        )
        job_id = uuid.uuid4()
        await connection.execute(
            text(
                "INSERT INTO acquisition_job "
                "(id, track_id, variant_key, state, bytes_done, bytes_total, "
                " progress_updated_at, locked_by) "
                "VALUES (:id, :track_id, :variant_key, :state, 500, 1000, :now, "
                " :locked_by)"
            ),
            {
                "id": job_id,
                "track_id": track_id,
                "variant_key": variant_key,
                "state": state,
                "now": dirty_now,
                "locked_by": locked_by,
            },
        )
        return job_id

    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            job_failed_id = await _seed_dirty_job(
                connection, artist_id=artist_id, variant_key="progreso-failed", state="failed"
            )
            job_transient_id = await _seed_dirty_job(
                connection,
                artist_id=artist_id,
                variant_key="progreso-transient",
                state="downloading",
                # H-4: `retry_job_after_transient_failure` ahora exige
                # fencing (`locked_by = :worker_id`) -- se siembra ya
                # "reclamado" por el mismo worker que la llamada de abajo va
                # a usar, igual que lo dejaría `_claim_next_job` de verdad.
                locked_by=retrying_worker_id,
            )
            job_lease_id = await _seed_dirty_job(
                connection, artist_id=artist_id, variant_key="progreso-lease", state="downloading"
            )
            # S3b1: la vuelta a cola del worker exige el intento abierto.
            await connection.execute(
                text(
                    "INSERT INTO job_attempt (id, job_id, attempt_no, worker_id) "
                    "VALUES (:id, :job_id, 1, :worker_id)"
                ),
                {"id": uuid.uuid4(), "job_id": job_transient_id, "worker_id": retrying_worker_id},
            )
    finally:
        await owner_engine.dispose()

    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with app_engine.begin() as connection:
            await store.retry_failed_job(connection, job_id=job_failed_id)
    finally:
        await app_engine.dispose()

    # Las otras dos sentencias son del worker y escriben `phase`, que `melora_app`
    # no puede tocar desde 0035 (D3-A2): se ejecutan con el rol que las usa.
    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        async with worker_engine.begin() as connection:
            await store.retry_job_after_transient_failure(
                connection,
                job_id=job_transient_id,
                worker_id=retrying_worker_id,
                attempt_no=1,
                attempts=1,
                backoff_seconds=30.0,
                failure_class=FailureClass.TRANSIENT.value,
                failure_reason="corte de red",
            )
            await store.requeue_job_after_lease_expiry(
                connection,
                job_id=job_lease_id,
                attempts=1,
                lease_recoveries=1,
                backoff_seconds=30.0,
                failure_class=FailureClass.TRANSIENT.value,
                failure_reason="lease vencido; el worker no renovó a tiempo",
            )
    finally:
        await worker_engine.dispose()

    filas = await _owner_rows(
        test_db_env,
        "SELECT id, state, bytes_done, bytes_total, progress_updated_at "
        "FROM acquisition_job WHERE id IN (:a, :b, :c)",
        {"a": job_failed_id, "b": job_transient_id, "c": job_lease_id},
    )
    por_id = {fila["id"]: fila for fila in filas}

    for job_id, origen in (
        (job_failed_id, "retry_failed_job"),
        (job_transient_id, "retry_job_after_transient_failure"),
        (job_lease_id, "requeue_job_after_lease_expiry"),
    ):
        fila = por_id[job_id]
        assert fila["state"] == "queued", f"{origen}: no reencoló a 'queued'"
        assert fila["bytes_done"] == 0, f"{origen}: no limpió bytes_done"
        assert fila["bytes_total"] is None, f"{origen}: no limpió bytes_total"
        assert fila["progress_updated_at"] is None, f"{origen}: no limpió progress_updated_at"



class _AlwaysFailingAudioSource:
    """Falla siempre con `TRANSIENT`: el worker reencola con *backoff*."""

    async def probe(self, video_id: str) -> Any:  # pragma: no cover - no usado aquí
        raise NotImplementedError

    async def acquire(self, request: Any, on_progress: Any = None) -> AcquiredAudio:
        raise AudioSourceError("corte de red", failure_class=FailureClass.TRANSIENT)


async def test_el_reintento_transitorio_deja_next_attempt_at_calculado_por_la_base(
    test_db_env: Settings, tmp_path: Path
) -> None:
    """ADR-0028 §2.6: `next_attempt_at` es `now() + backoff` **del reloj de la
    base**, no el del worker. Con el reloj del worker un día atrasado, un valor
    calculado en Python caería en el pasado y el job volvería a ser elegible de
    inmediato; el de la base queda ~30 s en el futuro.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track_with_recording(
                connection, artist_id, variant_key="reloj-base", video_id="video-reloj"
            )
    finally:
        await owner_engine.dispose()

    user_id = await _insert_user(test_db_env, suffix="reloj")
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        service = AcquisitionService(
            engine=app_engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
        )
        ensured = await service.ensure_playable(
            track_id=track_id,
            variant_key="reloj-base",
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
        assert ensured.job_id is not None

        skewed_worker = AcquisitionWorker(
            engine=worker_engine,
            audio_source=_AlwaysFailingAudioSource(),
            settings=WorkerSettings(),
            tmp_jobs_root=tmp_path / "jobs",
            run_ffprobe=_fake_ffprobe_runner,
            media_root=tmp_path / "media",
            random_unit=lambda: 0.5,
            clock=lambda: datetime.now(timezone.utc) - timedelta(days=1),
        )
        assert await skewed_worker.run_once() is True
    finally:
        await worker_engine.dispose()
        await app_engine.dispose()

    filas = await _owner_rows(
        test_db_env,
        "SELECT state, "
        "  EXTRACT(EPOCH FROM (next_attempt_at - clock_timestamp())) AS remaining_seconds "
        "FROM acquisition_job WHERE id = :id",
        {"id": ensured.job_id},
    )
    assert filas[0]["state"] == "queued"
    assert 0 < float(filas[0]["remaining_seconds"]) <= 30.0


async def test_un_job_reclamado_que_falla_con_rate_limited_frena_el_planificador(
    test_db_env: Settings, tmp_path: Path, unpaced_scheduler: None
) -> None:
    """S3c, punta a punta: el worker reclama con `melora_claim_jobs`, el
    proveedor falla con `RATE_LIMITED` y el cierre informa a
    `melora_scheduler_report`. Quedan escritos `job_attempt.scheduler_outcome` y
    el freno de `acquisition_scheduler`.
    """
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track_with_recording(
                connection, artist_id, variant_key="informe-rl", video_id="video-informe-rl"
            )
    finally:
        await owner_engine.dispose()
    user_id = await _insert_user(test_db_env, suffix="informe-rl")

    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        ensured = await AcquisitionService(
            engine=app_engine, settings=AcquisitionSettings(max_active_requests_per_user=None)
        ).ensure_playable(
            track_id=track_id,
            variant_key="informe-rl",
            user_id=user_id,
            origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
        )
        job_id = ensured.job_id
        assert job_id is not None

        acquisition_worker = AcquisitionWorker(
            engine=worker_engine,
            audio_source=_FailOnceThenWriteAudioSource(
                content=os.urandom(16),
                failure_class=FailureClass.RATE_LIMITED,
                scheduler_outcome=SchedulerOutcome.RATE_LIMITED,
            ),
            settings=WorkerSettings(),
            tmp_jobs_root=tmp_path / "jobs",
            run_ffprobe=_fake_ffprobe_runner,
            media_root=tmp_path / "media",
        )
        assert await acquisition_worker.run_once() is True
    finally:
        await app_engine.dispose()
        await worker_engine.dispose()

    attempts = await _owner_rows(
        test_db_env,
        "SELECT scheduler_outcome, ended_at FROM job_attempt WHERE job_id = :id",
        {"id": job_id},
    )
    assert [row["scheduler_outcome"] for row in attempts] == ["rate_limited"]
    assert attempts[0]["ended_at"] is not None

    scheduler = (
        await _owner_rows(
            test_db_env,
            "SELECT brake_level, brake_reason, brake_until > now() AS is_braking "
            "FROM acquisition_scheduler WHERE id = 1",
        )
    )[0]
    assert scheduler["brake_level"] >= 1
    assert scheduler["brake_reason"] == "rate_limited"
    assert scheduler["is_braking"] is True
