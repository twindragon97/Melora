"""M15 S3d-IT: lo que la migración 0038 deja (y quita) a `melora_worker`.

Todo se ejecuta **conectado como `melora_worker`**, salvo lo que se dice. Postgres
comprueba los privilegios de columna al analizar la sentencia, así que un `UPDATE`
prohibido falla con `42501` aunque no case ninguna fila; aun así se siembra un job
reclamado de verdad (con su intento abierto) para que el `UPDATE` permitido toque
una fila real.

`SET col = col` basta para ejercer el privilegio sin inventar un valor válido por
columna.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition import worker as worker_module
from melora.platform.config import Settings

from tests.integration.test_worker_scheduler import (  # noqa: F401  (fixtures autouse)
    _migrated,
    _ScriptedAudioSource,
    _insert_artist,
    _insert_queued_job,
    _insert_user,
    _make_worker,
    _owner_rows,
    _run_once_guarded,
    worker_engine,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("unpaced_scheduler")]

_INSUFFICIENT_PRIVILEGE = "42501"

_JOB_GRANTED = (
    "state", "phase", "attempts", "lease_recoveries", "next_attempt_at", "failure_class",
    "failure_reason", "resulting_asset_id", "terminal_at", "bytes_done", "bytes_total",
    "progress_updated_at",
)
_JOB_FORBIDDEN_REQUIRED = (
    "locked_by", "lease_expires_at", "admin_priority", "first_eligible_at", "cancel_requested",
)
_ATTEMPT_GRANTED = ("ended_at", "error_class", "error_detail", "bytes_done", "source_ref")
_ATTEMPT_FORBIDDEN_REQUIRED = (
    "scheduler_outcome", "started_at", "attempt_no", "job_id", "worker_id",
)


async def _all_columns(settings: Settings, table: str) -> list[str]:
    rows = await _owner_rows(
        settings,
        "SELECT column_name::text AS name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = :table",
        {"table": table},
    )
    return [row["name"] for row in rows]


async def _sqlstate(engine: AsyncEngine, sql: str, params: dict | None = None) -> str | None:
    """Ejecuta `sql` en una transacción; devuelve el SQLSTATE si falla, `None` si no."""
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    except DBAPIError as error:
        return error.orig.sqlstate
    return None


async def _claimed_job(settings: Settings, engine: AsyncEngine) -> uuid.UUID:
    """Job reclamado por el worker: `downloading`, con un intento abierto."""
    artist_id = await _insert_artist(settings)
    user_id = await _insert_user(settings, "grants")
    job_id = await _insert_queued_job(
        settings,
        artist_id=artist_id,
        user_id=user_id,
        video_id="sit-grants",
        requested_ago_seconds=10,
    )
    claim = await worker_module._claim_next_job(
        engine, worker_id="sit-grants", lease_ttl=timedelta(seconds=120)
    )
    assert isinstance(claim, worker_module.ClaimedJob) and claim.id == job_id
    return job_id


async def test_el_worker_conecta_como_melora_worker(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    async with worker_engine.connect() as connection:
        current = (await connection.execute(text("SELECT current_user"))).scalar_one()
    assert current == "melora_worker"


async def test_acquisition_job_solo_deja_actualizar_las_columnas_concedidas(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    job_id = await _claimed_job(test_db_env, worker_engine)
    columns = await _all_columns(test_db_env, "acquisition_job")
    forbidden = [name for name in columns if name not in _JOB_GRANTED]
    assert set(_JOB_FORBIDDEN_REQUIRED) <= set(forbidden)
    assert set(_JOB_GRANTED) <= set(columns)

    for column in forbidden:
        state = await _sqlstate(
            worker_engine,
            f'UPDATE acquisition_job SET "{column}" = "{column}" WHERE id = :id',
            {"id": job_id},
        )
        assert state == _INSUFFICIENT_PRIVILEGE, f"acquisition_job.{column}: {state}"
    for column in _JOB_GRANTED:
        state = await _sqlstate(
            worker_engine,
            f'UPDATE acquisition_job SET "{column}" = "{column}" WHERE id = :id',
            {"id": job_id},
        )
        assert state is None, f"acquisition_job.{column} debería poder actualizarse: {state}"


async def test_job_attempt_solo_deja_actualizar_las_columnas_concedidas(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    job_id = await _claimed_job(test_db_env, worker_engine)
    columns = await _all_columns(test_db_env, "job_attempt")
    forbidden = [name for name in columns if name not in _ATTEMPT_GRANTED]
    assert set(_ATTEMPT_FORBIDDEN_REQUIRED) <= set(forbidden)
    assert set(_ATTEMPT_GRANTED) <= set(columns)

    for column in forbidden:
        state = await _sqlstate(
            worker_engine,
            f'UPDATE job_attempt SET "{column}" = "{column}" WHERE job_id = :id',
            {"id": job_id},
        )
        assert state == _INSUFFICIENT_PRIVILEGE, f"job_attempt.{column}: {state}"
    for column in _ATTEMPT_GRANTED:
        state = await _sqlstate(
            worker_engine,
            f'UPDATE job_attempt SET "{column}" = "{column}" WHERE job_id = :id',
            {"id": job_id},
        )
        assert state is None, f"job_attempt.{column} debería poder actualizarse: {state}"


async def test_el_worker_no_puede_insertar_en_job_attempt(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    job_id = await _claimed_job(test_db_env, worker_engine)
    state = await _sqlstate(
        worker_engine,
        "INSERT INTO job_attempt (id, job_id, attempt_no, worker_id, started_at) "
        "VALUES (:id, :job_id, 99, 'x', now())",
        {"id": uuid.uuid4(), "job_id": job_id},
    )
    assert state == _INSUFFICIENT_PRIVILEGE
    rows = await _owner_rows(
        test_db_env, "SELECT count(*) AS n FROM job_attempt WHERE job_id = :id", {"id": job_id}
    )
    assert rows[0]["n"] == 1, "sólo el intento que creó melora_claim_jobs"


async def test_un_intento_cerrado_es_definitivo_tambien_para_el_propietario(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    job_id = await _claimed_job(test_db_env, worker_engine)
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    params = {"id": job_id}
    try:
        # Abierto: el propietario y el worker pueden escribir.
        assert (
            await _sqlstate(
                owner_engine, "UPDATE job_attempt SET bytes_done = 1 WHERE job_id = :id", params
            )
            is None
        )
        assert (
            await _sqlstate(
                worker_engine, "UPDATE job_attempt SET bytes_done = 2 WHERE job_id = :id", params
            )
            is None
        )
        # Se cierra: la última escritura permitida.
        assert (
            await _sqlstate(
                worker_engine, "UPDATE job_attempt SET ended_at = now() WHERE job_id = :id", params
            )
            is None
        )
        # Cerrado: MLR03 para el worker y para el propietario.
        for engine in (worker_engine, owner_engine):
            for sql in (
                "UPDATE job_attempt SET bytes_done = 3 WHERE job_id = :id",
                "UPDATE job_attempt SET ended_at = NULL WHERE job_id = :id",
            ):
                assert await _sqlstate(engine, sql, params) == "MLR03", sql
    finally:
        await owner_engine.dispose()
    rows = await _owner_rows(
        test_db_env, "SELECT bytes_done, ended_at FROM job_attempt WHERE job_id = :id", params
    )
    assert rows[0]["bytes_done"] == 2 and rows[0]["ended_at"] is not None


async def test_el_worker_sigue_funcionando_de_punta_a_punta_sin_esos_permisos(
    test_db_env: Settings, worker_engine: AsyncEngine, tmp_path: Path
) -> None:
    artist_id = await _insert_artist(test_db_env)
    user_id = await _insert_user(test_db_env, "e2e")
    job_id = await _insert_queued_job(
        test_db_env,
        artist_id=artist_id,
        user_id=user_id,
        video_id="sit-grants-e2e",
        requested_ago_seconds=10,
    )
    worker = _make_worker(worker_engine, tmp_path, _ScriptedAudioSource())

    assert await _run_once_guarded(worker) is True

    jobs = await _owner_rows(
        test_db_env,
        "SELECT state, locked_by, lease_expires_at FROM acquisition_job WHERE id = :id",
        {"id": job_id},
    )
    assert jobs[0]["state"] == "available"
    assert jobs[0]["locked_by"] is None and jobs[0]["lease_expires_at"] is None
    attempts = await _owner_rows(
        test_db_env,
        "SELECT ended_at, scheduler_outcome FROM job_attempt WHERE job_id = :id",
        {"id": job_id},
    )
    assert len(attempts) == 1
    assert attempts[0]["ended_at"] is not None and attempts[0]["scheduler_outcome"] == "clean"
