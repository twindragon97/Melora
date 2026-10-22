"""Scheduler Concurrency Gate, pieza G-b: I6 (cobro), topología B.

I6 (ADR-0028 §8): para cada usuario, `claims_charged` = número de reclamaciones
confirmadas (filas de `job_attempt`) de jobs que lo tenían como solicitante en la
instantánea. En estos casos los solicitantes no cambian durante la ejecución, así que la
instantánea es el conjunto sembrado por la fixture (cada job tiene un único solicitante,
que se cuenta sea cual sea su `state` posterior: al terminar el job pasa a `available`).
`virtual_time` no se afirma aquí. La reserva admin no cobra, pero en M15 no hay ninguna.

Inyecciones: rollback tras el cobro, vencimiento de la lease (2 s) y muerte del proceso a
mitad (selector trampa con la transacción abierta y ociosa, muerto con `Process.kill()`).
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.settings import WorkerBackoffSettings, WorkerSettings
from melora.acquisition.worker import AcquisitionWorker
from tests.concurrency.conftest import (
    REPETITIONS,
    SchedulerRepetition,
    SelectorFleet,
    query_rows,
)
from tests.concurrency.selector_process import FakeAudioSource

pytestmark = pytest.mark.concurrency

SELECTORS = 4
USERS = 4
JOBS_PER_USER = 3
LEASE_TTL_SECONDS = 2
STEP_DEADLINE_SECONDS = 15.0

_CLAIM_SQL = text("SELECT job_id, attempt_no FROM melora_claim_jobs(:worker_id, 1, :lease_ttl)")

_CHARGE_VS_ATTEMPTS_SQL = (
    "SELECT app_user.username, state_row.claims_charged, ("
    "  SELECT count(*) FROM job_attempt AS attempt WHERE EXISTS ("
    "    SELECT 1 FROM job_requester AS requester "
    "    WHERE requester.job_id = attempt.job_id AND requester.user_id = state_row.user_id)"
    ") AS confirmed_claims "
    "FROM user_scheduler_state AS state_row "
    "JOIN app_user ON app_user.id = state_row.user_id "
    "WHERE app_user.username LIKE 'cc-%' ORDER BY app_user.username"
)


def assert_charge_equals_confirmed_claims(run: SchedulerRepetition) -> list[dict]:
    rows = query_rows(run.settings, _CHARGE_VS_ATTEMPTS_SQL)
    assert len(rows) == USERS, f"I6: se esperaban {USERS} usuarios con estado, hay {len(rows)}"
    for row in rows:
        assert row["claims_charged"] == row["confirmed_claims"], (
            f"I6: {row['username']} cobrado {row['claims_charged']} veces con "
            f"{row['confirmed_claims']} reclamaciones confirmadas"
        )
    return rows


def _claim_in_transaction(run: SchedulerRepetition, *, commit: bool, lease_ttl: timedelta) -> int:
    """Una reclamación con el rol del worker; con `commit=False` termina en ROLLBACK.

    Devuelve cuántos jobs devolvió la función (0 = fila centinela).
    """

    async def claim() -> int:
        engine = create_async_engine(run.settings.worker_database_url, poolclass=NullPool)
        try:
            connection = await engine.connect()
            try:
                rows = (
                    await connection.execute(
                        _CLAIM_SQL, {"worker_id": "cc-direct-claim", "lease_ttl": lease_ttl}
                    )
                ).all()
                if commit:
                    await connection.commit()
                else:
                    await connection.rollback()
                return sum(1 for row in rows if row.job_id is not None)
            finally:
                await connection.close()
        finally:
            await engine.dispose()

    return asyncio.run(claim())


def _wait_until(condition, description: str, deadline_seconds: float = STEP_DEADLINE_SECONDS):
    deadline = time.monotonic() + deadline_seconds
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"plazo vencido esperando: {description}")
        time.sleep(0.05)


def _backend_is_present(run: SchedulerRepetition, backend_pid: int) -> bool:
    return bool(
        query_rows(
            run.settings,
            "SELECT 1 AS present FROM pg_stat_activity WHERE pid = :pid",
            {"pid": backend_pid},
        )
    )


def _wait_until_postgres_rolled_back(run: SchedulerRepetition, backend_pid: int) -> None:
    """Espera a que el backend de la trampa desaparezca; si no, lo termina."""
    deadline = time.monotonic() + 5.0
    while _backend_is_present(run, backend_pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    if _backend_is_present(run, backend_pid):
        query_rows(run.settings, "SELECT pg_terminate_backend(:pid) AS done", {"pid": backend_pid})
        _wait_until(
            lambda: not _backend_is_present(run, backend_pid),
            "que PostgreSQL deshaga la transacción de la trampa",
        )


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i6_charge_equals_confirmed_claims_after_load(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """I6 base: tras una carga con 4 selectores el cobro cuadra con los intentos."""
    run = scheduler_repetition
    run.configure()
    run.seed(users=USERS, jobs_per_user=JOBS_PER_USER)

    run.run_selectors_until_drained(SELECTORS)

    rows = assert_charge_equals_confirmed_claims(run)
    assert sum(row["claims_charged"] for row in rows) == run.seeded_job_count
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i6_claim_rolled_back_after_charging_leaves_no_charge_and_no_attempt(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Inyección 1: una reclamación que cobra y luego hace ROLLBACK no deja nada."""
    run = scheduler_repetition
    run.configure()
    run.seed(users=USERS, jobs_per_user=JOBS_PER_USER)

    claimed_then_rolled_back = _claim_in_transaction(
        run, commit=False, lease_ttl=timedelta(minutes=2)
    )

    assert claimed_then_rolled_back == 1, "la reclamación de prueba debía tomar un job"
    assert run.attempts() == [], "el ROLLBACK dejó un intento"
    assert all(row["claims_charged"] == 0 for row in assert_charge_equals_confirmed_claims(run))
    assert query_rows(
        run.settings, "SELECT count(*) AS n FROM acquisition_job WHERE state <> 'queued'"
    ) == [{"n": 0}], "el ROLLBACK dejó un job fuera de `queued`"

    run.run_selectors_until_drained(SELECTORS)

    rows = assert_charge_equals_confirmed_claims(run)
    assert sum(row["claims_charged"] for row in rows) == run.seeded_job_count
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i6_expired_lease_is_charged_twice_and_both_claims_have_an_attempt(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Inyección 2: un selector reclama con lease de 2 s y se cuelga sin renovar.

    El reaper real devuelve el job a la cola (con el backoff de prueba a cero para no
    esperar 30 s) y los selectores lo reclaman otra vez: dos cobros, dos intentos.
    """
    run = scheduler_repetition
    run.configure()
    run.seed(users=USERS, jobs_per_user=JOBS_PER_USER)

    assert _claim_in_transaction(
        run, commit=True, lease_ttl=timedelta(seconds=LEASE_TTL_SECONDS)
    ) == 1
    hung_job_id = run.attempts()[0]["job_id"]
    _wait_until(
        lambda: query_rows(
            run.settings,
            "SELECT 1 AS expired FROM acquisition_job WHERE id = :id AND lease_expires_at < now()",
            {"id": hung_job_id},
        ),
        "el vencimiento de la lease",
    )

    async def reap() -> int:
        engine = create_async_engine(run.settings.worker_database_url, poolclass=NullPool)
        try:
            worker = AcquisitionWorker(
                engine=engine,
                audio_source=FakeAudioSource(),  # type: ignore[arg-type]
                settings=WorkerSettings(
                    backoff=WorkerBackoffSettings(base_seconds=0.0, jitter_fraction=0.0)
                ),
                tmp_jobs_root=run._work_dir / "reaper-jobs",
                worker_id="cc-reaper",
                media_root=run._work_dir / "reaper-media",
            )
            return await worker.reap_expired_leases()
        finally:
            await engine.dispose()

    assert asyncio.run(reap()) == 1
    assert query_rows(
        run.settings,
        "SELECT state FROM acquisition_job WHERE id = :id",
        {"id": hung_job_id},
    ) == [{"state": "queued"}], "el reaper no devolvió el job a la cola"
    # Antes de que nadie lo reclame de nuevo: un intento, cerrado, y un cobro.
    first = run.attempts()
    assert len(first) == 1 and first[0]["ended_at"] is not None
    assert_charge_equals_confirmed_claims(run)

    run.run_selectors_until_drained(SELECTORS)

    attempts_of_hung_job = [a for a in run.attempts() if a["job_id"] == hung_job_id]
    assert [a["attempt_no"] for a in attempts_of_hung_job] == [1, 2]
    rows = assert_charge_equals_confirmed_claims(run)
    assert sum(row["claims_charged"] for row in rows) == run.seeded_job_count + 1
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i6_process_killed_mid_claim_leaves_no_charge_and_no_attempt(
    scheduler_repetition: SchedulerRepetition, selector_fleet: SelectorFleet, repetition: int
) -> None:
    """Inyección 3: la trampa reclama, queda con la transacción abierta y ociosa y muere."""
    run = scheduler_repetition
    run.configure()
    run.seed(users=USERS, jobs_per_user=JOBS_PER_USER)

    trap, claimed_count, backend_pid, ready_event = selector_fleet.start_trap()
    assert ready_event.wait(STEP_DEADLINE_SECONDS), "la trampa no llegó a reclamar"
    assert claimed_count.value == 1, "la trampa debía haber reclamado un job"
    assert _backend_is_present(run, backend_pid.value), "la trampa no tiene backend vivo"

    trap.kill()
    trap.process.join(5.0)
    assert not trap.process.is_alive()
    _wait_until_postgres_rolled_back(run, backend_pid.value)

    assert run.attempts() == [], "la muerte a mitad dejó un intento"
    assert all(row["claims_charged"] == 0 for row in assert_charge_equals_confirmed_claims(run))
    assert query_rows(
        run.settings, "SELECT count(*) AS n FROM acquisition_job WHERE state <> 'queued'"
    ) == [{"n": 0}], "la muerte a mitad dejó un job fuera de `queued`"

    run.run_selectors_until_drained(SELECTORS)

    rows = assert_charge_equals_confirmed_claims(run)
    assert sum(row["claims_charged"] for row in rows) == run.seeded_job_count
    run.assert_every_active_requester_has_scheduler_state()
