"""Integración del aviso de progreso del worker (M19 S5-IT, spec §5).

Criterio heredado de M14, "la barra avanza de forma progresiva": con una
fuente falsa que emite 20 puntos repartidos en 5 s, el camino REAL del worker
(`AcquisitionWorker.run_once`, `ProgressThrottle`, `LatestProgressWriter`,
`ProgressNotifier`, `pg_notify` en AUTOCOMMIT) publica avisos repartidos en el
tiempo y no todos juntos al final. La escucha es una conexión `LISTEN
melora_progress` real contra `melora_ci`.

Depende del reloj de pared (5 s de emisión), así que los márgenes son holgados:
se exigen >= 8 de ~22 avisos posibles, el primero antes de 1,5 s y >= 3 s entre
el primero y el último, cuando lo esperado es ~5 s.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import FailureClass, JobPhase
from melora.acquisition.progress_notifier import PROGRESS_CHANNEL
from melora.acquisition.settings import WorkerSettings
from melora.acquisition.worker import AcquiredAudio, AcquisitionWorker
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.providers.audio_source import AcquisitionProgress, AudioSourceError
from melora.realtime.listener import ProgressNotice, parse_progress_payload
from tests.integration.test_acquisition_worker_chain import (
    _TRUNCATE,
    _fake_ffprobe_runner,
    _insert_artist,
    _insert_queued_job,
    _insert_track_with_recording,
    _owner_execute,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("unpaced_scheduler")]

_POINT_COUNT = 20
_EMISSION_SECONDS = 5.0
_TOTAL_BYTES = 20_000
_RUN_TIMEOUT_SECONDS = 60.0
_SETTLE_SECONDS = 0.5


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


class _ProgressEmittingAudioSource:
    """Emite `_POINT_COUNT` puntos de bytes crecientes repartidos en
    `_EMISSION_SECONDS`, y escribe un fichero de verdad al final.

    `fail_first_attempt_after` hace que la primera llamada emita sólo esos
    puntos y falle de forma reintentable (para la prueba del cambio de intento).
    """

    def __init__(self, *, fail_first_attempt_after: int | None = None) -> None:
        self._fail_first_attempt_after = fail_first_attempt_after
        self.acquire_calls = 0

    async def probe(self, video_id: str) -> Any:  # pragma: no cover
        raise NotImplementedError

    async def acquire(self, request: Any, on_progress: Any = None) -> AcquiredAudio:
        self.acquire_calls += 1
        failing = self._fail_first_attempt_after is not None and self.acquire_calls == 1
        points = self._fail_first_attempt_after if failing else _POINT_COUNT
        pause = _EMISSION_SECONDS / _POINT_COUNT
        for index in range(1, points + 1):
            await asyncio.sleep(pause)
            on_progress(
                AcquisitionProgress(
                    downloaded_bytes=index * (_TOTAL_BYTES // _POINT_COUNT),
                    total_bytes=_TOTAL_BYTES,
                    speed_bps=None,
                    eta_s=None,
                )
            )
        if failing:
            raise AudioSourceError("fallo pasajero", failure_class=FailureClass.TRANSIENT)
        request.destination_dir.mkdir(parents=True, exist_ok=True)
        file_path = request.destination_dir / f"{request.video_id}.webm"
        file_path.write_bytes(os.urandom(256))
        return AcquiredAudio(file_path=file_path)


async def _listen(settings: Settings, received: list[tuple[float, str]]) -> asyncpg.Connection:
    credentials = settings.db_app
    connection = await asyncpg.connect(
        user=credentials.user,
        password=credentials.password,
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
        timeout=10,
    )

    def on_message(_connection: Any, _pid: int, _channel: str, payload: str) -> None:
        received.append((time.monotonic(), payload))

    await connection.add_listener(PROGRESS_CHANNEL, on_message)
    return connection


async def _seed_queued_job(settings: Settings) -> uuid.UUID:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track_with_recording(
                connection, artist_id, variant_key="v1", video_id="video-cadence-1"
            )
            return await _insert_queued_job(connection, track_id=track_id, variant_key="v1")
    finally:
        await engine.dispose()


def _parse_all(received: list[tuple[float, str]]) -> list[tuple[float, ProgressNotice]]:
    parsed: list[tuple[float, ProgressNotice]] = []
    for moment, payload in received:
        notice = parse_progress_payload(payload)
        assert notice is not None, f"payload que no pasa parse_progress_payload: {payload!r}"
        parsed.append((moment, notice))
    return parsed


async def _run_worker_once(
    settings: Settings, audio_source: _ProgressEmittingAudioSource, tmp_path: Path
) -> bool:
    engine = create_async_engine(settings.worker_database_url, poolclass=NullPool)
    worker = AcquisitionWorker(
        engine=engine,
        audio_source=audio_source,
        settings=WorkerSettings(),
        tmp_jobs_root=tmp_path / "jobs",
        run_ffprobe=_fake_ffprobe_runner,
        media_root=tmp_path / "media",
    )
    try:
        return await asyncio.wait_for(worker.run_once(), timeout=_RUN_TIMEOUT_SECONDS)
    finally:
        await engine.dispose()


async def test_los_avisos_de_progreso_salen_repartidos_en_el_tiempo(
    test_db_env: Settings, tmp_path: Path
) -> None:
    """20 puntos en 5 s => al menos 8 avisos, el primero pronto y repartidos,
    todos válidos, con `seq` estrictamente creciente y `ingesting` con `seq`
    nuevo.

    Mutaciones que esto detecta: avisar sólo al final, un throttle de 10 s,
    o un cambio de fase que repite el `seq` anterior.
    """
    job_id = await _seed_queued_job(test_db_env)
    received: list[tuple[float, str]] = []
    listener = await _listen(test_db_env, received)
    try:
        started_at = time.monotonic()
        assert await _run_worker_once(test_db_env, _ProgressEmittingAudioSource(), tmp_path)
        await asyncio.sleep(_SETTLE_SECONDS)
    finally:
        await asyncio.wait_for(listener.close(), timeout=10)

    notices = _parse_all(received)
    assert all(notice.job_id == job_id for _, notice in notices)
    assert len(notices) >= 8, f"sólo {len(notices)} avisos en {_EMISSION_SECONDS} s de emisión"

    first_moment, last_moment = notices[0][0], notices[-1][0]
    assert first_moment - started_at < 1.5, "el primer aviso tendría que salir al empezar"
    assert last_moment - first_moment >= 3.0, "los avisos no están repartidos en el tiempo"

    sequence = [notice.seq for _, notice in notices]
    assert sequence == sorted(set(sequence)), f"seq no estrictamente creciente: {sequence}"

    # El aviso de ingesting lleva el tamaño del fichero final, no la escala de la fuente.
    progress_bytes = [n.bytes_done for _, n in notices if n.phase is JobPhase.FETCHING]
    assert progress_bytes == sorted(progress_bytes)
    ingesting = [notice for _, notice in notices if notice.phase is JobPhase.INGESTING]
    assert ingesting, "falta el aviso del cambio a ingesting"
    previous_seqs = [n.seq for _, n in notices if n.phase is not JobPhase.INGESTING]
    assert ingesting[0].seq > max(previous_seqs)


async def test_un_nuevo_intento_reinicia_seq_a_uno(
    test_db_env: Settings, tmp_path: Path
) -> None:
    """El intento 1 falla de forma reintentable tras 3 puntos; el intento 2
    vuelve a empezar su `seq` en 1 y lleva `attempt_no` 2."""
    job_id = await _seed_queued_job(test_db_env)
    received: list[tuple[float, str]] = []
    listener = await _listen(test_db_env, received)
    audio_source = _ProgressEmittingAudioSource(fail_first_attempt_after=3)
    try:
        assert await _run_worker_once(test_db_env, audio_source, tmp_path)
        await _owner_execute(
            test_db_env,
            "UPDATE acquisition_job SET next_attempt_at = NULL WHERE id = :id",
            {"id": job_id},
        )
        assert await _run_worker_once(test_db_env, audio_source, tmp_path)
        await asyncio.sleep(_SETTLE_SECONDS)
    finally:
        await asyncio.wait_for(listener.close(), timeout=10)

    notices = [notice for _, notice in _parse_all(received)]
    first_attempt = [n.seq for n in notices if n.attempt_no == 1]
    second_attempt = [n.seq for n in notices if n.attempt_no == 2]
    assert first_attempt and second_attempt, "falta algún intento en los avisos"
    assert first_attempt[0] == 1
    assert second_attempt[0] == 1
    assert second_attempt == sorted(set(second_attempt))
