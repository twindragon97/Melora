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
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import worker as worker_module
from melora.acquisition.models import JobState
from melora.acquisition.service import AcquisitionService, EnsureOutcome
from melora.acquisition.settings import AcquisitionSettings, WorkerSettings
from melora.acquisition.models import RequesterOrigin
from melora.acquisition.worker import AcquiredAudio, AcquisitionWorker
from melora.catalog.availability import TrackAvailability, load_track_availability
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

#: Mismo conjunto que `test_acquisition_convergence.py`: la cola de admisión
#: depende del catálogo, y las tres pruebas de este fichero tocan
#: `audio_asset`/`track_asset` además.
_TRUNCATE = (
    "TRUNCATE job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, album_track, track, album, artist"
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
    return job_id


async def _insert_user(settings: Settings, *, suffix: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
        "role, status, created_at, updated_at) "
        "VALUES (:id, :username, :email, 'Worker Chain', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now())",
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
            worker_engine, worker_id="reaper-test", lease_ttl=timedelta(seconds=120), clock=lambda: now
        )
        assert claimed_requeue is not None
        assert claimed_requeue.id == job_requeue_id

        requeue_job_dir = tmp_jobs_root / str(job_requeue_id)
        requeue_job_dir.mkdir(parents=True)
        (requeue_job_dir / "partial.webm").write_bytes(b"incompleto")

        async with worker_engine.begin() as connection:
            await connection.execute(
                text("UPDATE acquisition_job SET lease_expires_at = :past WHERE id = :id"),
                {"past": now - timedelta(seconds=1), "id": job_requeue_id},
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
            worker_engine, worker_id="reaper-test", lease_ttl=timedelta(seconds=120), clock=lambda: now
        )
        assert claimed_poison is not None
        assert claimed_poison.id == job_poison_id

        poison_job_dir = tmp_jobs_root / str(job_poison_id)
        poison_job_dir.mkdir(parents=True)
        (poison_job_dir / "partial.webm").write_bytes(b"incompleto")

        async with worker_engine.begin() as connection:
            await connection.execute(
                text("UPDATE acquisition_job SET lease_expires_at = :past WHERE id = :id"),
                {"past": now - timedelta(seconds=1), "id": job_poison_id},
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
