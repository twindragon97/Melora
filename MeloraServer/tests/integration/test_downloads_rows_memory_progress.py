"""`GET /me/downloads?view=rows` sirve el progreso en memoria sólo si el job lo
confirma en la base (M19 S7a1, SA-1)."""

from __future__ import annotations

import uuid

import pytest

from melora.acquisition.models import JobPhase
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.realtime.listener import ProgressNotice
from tests.integration.test_bulk_download_service import _insert_tracks, _owner_execute
from tests.integration.test_bulk_downloads_http import (
    _Services,
    _ensure,
    _migrated,  # noqa: F401  (fixture autouse: migra y vacía las tablas)
    _rows,
    _user,
)

pytestmark = pytest.mark.asyncio


async def _make_downloading(settings: Settings, job_id: uuid.UUID, *, attempt_no: int) -> None:
    await _owner_execute(
        settings, "UPDATE acquisition_job SET state = 'downloading' WHERE id = :j", {"j": job_id}
    )
    await _owner_execute(
        settings,
        "INSERT INTO job_attempt (id, job_id, attempt_no, worker_id, source_ref) "
        "VALUES (gen_random_uuid(), :j, :n, 'w', 'x')",
        {"j": job_id, "n": attempt_no},
    )


def _notice(job_id: uuid.UUID, *, attempt_no: int) -> ProgressNotice:
    return ProgressNotice(
        job_id=job_id,
        attempt_no=attempt_no,
        seq=9,
        bytes_done=400,
        bytes_total=1000,
        phase=JobPhase.FETCHING,
    )


async def test_view_rows_sirve_el_aviso_del_intento_actual_y_lo_descarta_al_salir_de_downloading(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    cache = app.state.realtime.progress_cache
    try:
        user, headers = await _user(test_db_env, app)
        (track,) = await _insert_tracks(test_db_env, 1)
        job = await _ensure(services, user, track, "v0")
        await _make_downloading(test_db_env, job, attempt_no=1)

        cache.update(_notice(job, attempt_no=1))
        (row,) = await _rows(app, headers)
        assert (row["bytes_done"], row["percent"], row["phase"]) == (400, 40.0, "fetching")
        assert (row["attempt"], row["progress_seq"]) == (1, 9)

        cache.discard(job)
        cache.update(_notice(job, attempt_no=7))
        (row,) = await _rows(app, headers)
        assert row["bytes_done"] == 0, "un aviso de otro intento no debe servirse"
        assert (row["attempt"], row["progress_seq"]) == (1, None)

        await _owner_execute(
            test_db_env, "UPDATE acquisition_job SET state = 'queued' WHERE id = :j", {"j": job}
        )
        cache.discard(job)
        cache.update(_notice(job, attempt_no=1))
        assert cache.get(job) is not None
        (row,) = await _rows(app, headers)
        assert row["row_state"] == "queued"
        assert (row["attempt"], row["progress_seq"]) == (None, None)
        assert row["bytes_done"] == 0
        assert cache.get(job) is None, "fuera de downloading la entrada se descarta"

        # Foto atrasada: el worker ya emite el intento 2 y la foto sólo ve el 1.
        cache.update(_notice(job, attempt_no=2))
        await _rows(app, headers)
        assert cache.get(job) is not None, "un aviso de un intento posterior a la foto sobrevive"
    finally:
        await services.dispose()
