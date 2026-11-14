"""M24d S7c (§4.5): el worker no publica el audio de un job que el merge canceló.

El punto de control no bloqueado posterior a `acquire` se neutraliza (devuelve
siempre `False`) para reproducir la carrera: la bandera llega *después* de esa
lectura. Lo que queda en pie es la guarda bajo bloqueo justo antes de publicar.
`validating` SÍ publica (D-367).
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import worker as worker_module
from melora.acquisition.settings import WorkerSettings
from melora.acquisition.worker import AcquisitionWorker
from melora.platform.config import Settings
from tests.integration.test_acquisition_worker_chain import (  # noqa: F401
    _EXPECTED_DURATION_MS,
    _FileWritingAudioSource,
    _fake_ffprobe_runner,
    _insert_artist,
    _insert_queued_job,
    _insert_track_with_recording,
    _migrated,
    _owner_execute,
    _owner_rows,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("unpaced_scheduler")]


async def _run(test_db_env: Settings, tmp_path: Path, monkeypatch, midflight_sql: str | None):
    """Siembra un job `queued`, lo corre y aplica `midflight_sql` durante `acquire`."""
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            artist_id = await _insert_artist(connection)
            track_id = await _insert_track_with_recording(
                connection, artist_id, variant_key="guard", video_id="video-guard"
            )
            job_id = await _insert_queued_job(connection, track_id=track_id, variant_key="guard")
    finally:
        await engine.dispose()

    if midflight_sql is not None:

        async def _never_cancelled(engine, *, job_id):  # la carrera: la lectura sin bloqueo ya pasó
            return False

        monkeypatch.setattr(worker_module, "_is_cancel_requested", _never_cancelled)

    source = _FileWritingAudioSource(content=os.urandom(64), delay_seconds=0.3)
    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)

    async def _midflight() -> None:
        if midflight_sql is not None:
            await asyncio.sleep(0.1)
            await _owner_execute(test_db_env, midflight_sql, {"id": job_id})

    worker = AcquisitionWorker(
        engine=worker_engine,
        audio_source=source,
        settings=WorkerSettings(),
        tmp_jobs_root=tmp_path / "jobs",
        run_ffprobe=_fake_ffprobe_runner,
        media_root=tmp_path / "media",
    )
    try:
        claimed, _ = await asyncio.gather(worker.run_once(), _midflight())
    finally:
        await worker_engine.dispose()
    assert claimed is True
    assets = await _owner_rows(
        test_db_env, "SELECT asset_id FROM track_asset WHERE track_id = :t", {"t": track_id}
    )
    state = (
        await _owner_rows(test_db_env, "SELECT state FROM acquisition_job WHERE id = :id", {"id": job_id})
    )[0]["state"]
    return assets, state


async def test_a_cancelled_job_does_not_publish(test_db_env, tmp_path, monkeypatch) -> None:
    assets, state = await _run(
        test_db_env, tmp_path, monkeypatch,
        "UPDATE acquisition_job SET state = 'cancelled', terminal_at = now() WHERE id = :id",
    )
    assert assets == []
    assert state == "cancelled"


async def test_a_job_with_cancel_requested_does_not_publish(test_db_env, tmp_path, monkeypatch) -> None:
    assets, state = await _run(
        test_db_env, tmp_path, monkeypatch,
        "UPDATE acquisition_job SET cancel_requested = true WHERE id = :id",
    )
    assert assets == []
    assert state == "cancelled"


async def test_a_validating_job_that_finishes_does_publish(test_db_env, tmp_path, monkeypatch) -> None:
    """D-367: el merge no toca `validating`; el fichero se publica sobre la absorbida."""
    assets, _ = await _run(
        test_db_env, tmp_path, monkeypatch,
        "UPDATE acquisition_job SET state = 'validating' WHERE id = :id",
    )
    assert len(assets) == 1


async def test_a_normal_job_publishes(test_db_env, tmp_path, monkeypatch) -> None:
    assets, state = await _run(test_db_env, tmp_path, monkeypatch, None)
    assert len(assets) == 1
    assert state == "available"
