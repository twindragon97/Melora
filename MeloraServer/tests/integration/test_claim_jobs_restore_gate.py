"""`melora_claim_jobs` y la compuerta de restauracion (M25 P4, ADR-0010 §3.3.2 punto 4).

Con `restore_reconciliation.state <> 'idle'` el worker no reclama nada (fila centinela, job intacto, sin intento);
con `idle` reclama normal. Reutiliza los ayudantes de `test_worker_scheduler`.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.test_worker_scheduler import (  # noqa: F401 (la fixture autouse tiene que estar en este modulo)
    _insert_artist,
    _insert_queued_job,
    _insert_user,
    _migrated,
    _owner_execute,
    _owner_rows,
    worker_engine,
)
from melora.platform.config import Settings

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("unpaced_scheduler")]

_CLAIM = "SELECT job_id, retry_after_ms FROM melora_claim_jobs('gate-worker', 1, interval '60 seconds')"


async def _claim(engine: AsyncEngine) -> list[dict]:
    async with engine.begin() as connection:
        result = await connection.execute(text(_CLAIM))
        return [dict(row) for row in result.mappings()]


@pytest.fixture
async def _gate_idle_after(test_db_env: Settings):
    yield
    await _owner_execute(
        test_db_env,
        "UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, lease_expires_at = NULL, "
        "failed_step = NULL, error_code = NULL WHERE id = 1",
    )


# Los cuatro estados de la 0077 (`ck_restore_reconciliation_state`) menos `idle`. Cada uno lleva las columnas
# que sus CHECK de forma exigen: `running` necesita reclamante y lease en pareja
# (`ck_restore_reconciliation_running_claimed`, `..._claim_pair`) y `failed` necesita paso y codigo en pareja
# (`ck_restore_reconciliation_failure_pair`). Sin ellas el UPDATE no es posible, asi que no son un atajo.
_CLOSED_STATES = {
    "pending": "state = 'pending'",
    "running": "state = 'running', claimed_by = 'gate-restorer', lease_expires_at = now() + interval '1 hour'",
    "failed": "state = 'failed', failed_step = 1, error_code = 'gate_error'",
}


@pytest.mark.usefixtures("_gate_idle_after")
@pytest.mark.parametrize("state", list(_CLOSED_STATES))
async def test_con_la_compuerta_cerrada_no_se_reclama_nada(
    test_db_env: Settings, worker_engine: AsyncEngine, state: str
) -> None:
    artist_id = await _insert_artist(test_db_env)
    user_id = await _insert_user(test_db_env, "gate")
    job_id = await _insert_queued_job(
        test_db_env, artist_id=artist_id, user_id=user_id, video_id="sit-gate", requested_ago_seconds=10
    )
    await _owner_execute(test_db_env, f"UPDATE restore_reconciliation SET {_CLOSED_STATES[state]} WHERE id = 1")

    rows = await _claim(worker_engine)

    assert rows == [{"job_id": None, "retry_after_ms": None}]
    job = (await _owner_rows(test_db_env, "SELECT state FROM acquisition_job WHERE id = :id", {"id": job_id}))[0]
    assert job["state"] == "queued"
    assert await _owner_rows(test_db_env, "SELECT 1 FROM job_attempt") == []


@pytest.mark.usefixtures("_gate_idle_after")
async def test_sin_fila_de_compuerta_tampoco_se_reclama(test_db_env: Settings, worker_engine: AsyncEngine) -> None:
    artist_id = await _insert_artist(test_db_env)
    user_id = await _insert_user(test_db_env, "nogate")
    await _insert_queued_job(
        test_db_env, artist_id=artist_id, user_id=user_id, video_id="sit-nogate", requested_ago_seconds=10
    )
    await _owner_execute(test_db_env, "DELETE FROM restore_reconciliation")
    try:
        rows = await _claim(worker_engine)
    finally:
        await _owner_execute(test_db_env, "INSERT INTO restore_reconciliation (id, state) VALUES (1, 'idle')")

    assert rows == [{"job_id": None, "retry_after_ms": None}]


async def test_con_la_compuerta_abierta_se_reclama_normal(test_db_env: Settings, worker_engine: AsyncEngine) -> None:
    artist_id = await _insert_artist(test_db_env)
    user_id = await _insert_user(test_db_env, "open")
    job_id = await _insert_queued_job(
        test_db_env, artist_id=artist_id, user_id=user_id, video_id="sit-open", requested_ago_seconds=10
    )

    rows = await _claim(worker_engine)

    assert [row["job_id"] for row in rows] == [job_id]
    job = (await _owner_rows(test_db_env, "SELECT state FROM acquisition_job WHERE id = :id", {"id": job_id}))[0]
    assert job["state"] == "downloading"
