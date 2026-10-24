"""Scheduler Concurrency Gate, pieza G-e1: I19 (slot viejo vivo), topología A.

Topología A = 1 proceso × 4 slots, con el mismo `worker_id` para los cuatro. Es el caso en
que el fencing por `worker_id` no basta: el slot viejo y el nuevo son el mismo worker, y sólo
el `attempt_no` distingue un intento del otro.

Guion (ADR-0028 §8, I19). Un job J:
1. el slot 1 lo reclama (intento 1) y lo retiene más que su lease sin morir: el proveedor
   falso no acaba y su latido no empieza (`stalled_heartbeats`);
2. el reaper real del proceso vence la lease, cierra el intento 1 y reencola;
3. otro slot **del mismo proceso** reclama J (intento 2) y el proveedor lo retiene;
4. con el intento 2 abierto, el slot 1 despierta: su latido devuelve `false` y (F8) cancela
   su intento sin informe ni cierre; si el informe se adelantara, recibiría `MLR02`. En los
   dos caminos no cierra ni transiciona nada (la sonda de abajo comprueba `MLR02` directo);
5. el intento 2 sigue abierto, sin `scheduler_outcome`, y termina bien.

Se ven desde fuera con los avisos que el worker ya registra (`log_watches`) y con el estado de
la base; además se llama a `melora_renew_lease` y `melora_scheduler_report` con la identidad
del slot viejo desde el proceso de pytest.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from melora.acquisition.models import SchedulerOutcome
from melora.acquisition.worker import _sqlstate
from tests.concurrency.conftest import (
    REPETITIONS,
    SchedulerRepetition,
    bounded_owner_engine,
    query_rows,
)
from tests.concurrency.selector_process import SelectorConfig, VideoBehaviour

pytestmark = pytest.mark.concurrency

OLD_SLOT_VIDEO = "cc-old-slot"
OTHER_VIDEOS = ["cc-other-1", "cc-other-2", "cc-other-3"]
#: Lo más corto que admite `melora_claim_jobs` (1 s a 1 h).
LEASE_TTL_SECONDS = 1.0
HEARTBEAT_INTERVAL_SECONDS = 0.2
RETRY_SECONDS = 0.3
STEP_TIMEOUT_SECONDS = 20.0
LEASE_EXPIRED_DETAIL = "lease vencido; el worker no cerró el intento"
ATTEMPT_LOST_SQLSTATE = "MLR02"


def _attempts_of(run: SchedulerRepetition, video_id: str) -> list[dict]:
    return query_rows(
        run.settings,
        "SELECT attempt.attempt_no, attempt.worker_id, attempt.ended_at, attempt.error_class, "
        "attempt.error_detail, attempt.scheduler_outcome FROM job_attempt AS attempt "
        "JOIN acquisition_job AS job ON job.id = attempt.job_id "
        "WHERE job.variant_key = :video_id ORDER BY attempt.attempt_no",
        {"video_id": video_id},
    )


def _job_of(run: SchedulerRepetition, video_id: str) -> dict:
    return query_rows(
        run.settings,
        "SELECT id, state, locked_by, lease_expires_at, attempts FROM acquisition_job "
        "WHERE variant_key = :video_id",
        {"video_id": video_id},
    )[0]


def _scheduler_snapshot(run: SchedulerRepetition) -> dict:
    row = run.scheduler_row()
    return {
        name: row[name]
        for name in (
            "brake_level",
            "clean_since_brake",
            "last_signal_at",
            "brake_signal_jobs",
            "unavailable_streak_jobs",
        )
    }


async def _old_slot_identity_probe(
    run: SchedulerRepetition, worker_id: str, job_id: object, attempt_no: int
) -> tuple[bool, str | None]:
    """Latido e informe con la identidad del slot viejo; nada se confirma (no hay commit)."""
    engine = bounded_owner_engine(run.settings)
    try:
        async with engine.connect() as connection:
            renewed = bool(
                await connection.scalar(
                    text("SELECT melora_renew_lease(:worker_id, :job_id, :attempt_no, :ttl)"),
                    {
                        "worker_id": worker_id,
                        "job_id": job_id,
                        "attempt_no": attempt_no,
                        "ttl": timedelta(seconds=10),
                    },
                )
            )
        async with engine.connect() as connection:
            try:
                await connection.scalar(
                    text(
                        "SELECT melora_scheduler_report(:worker_id, :job_id, :attempt_no, :outcome)"
                    ),
                    {
                        "worker_id": worker_id,
                        "job_id": job_id,
                        "attempt_no": attempt_no,
                        "outcome": SchedulerOutcome.CLEAN.value,
                    },
                )
            except DBAPIError as error:
                return renewed, _sqlstate(error)
            return renewed, None
    finally:
        await engine.dispose()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i19_old_slot_cannot_report_renew_or_close_the_new_attempt(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """I19, topología A: un proceso, cuatro slots, un mismo `worker_id`."""
    run = scheduler_repetition
    run.configure(max_parallel_jobs=4, start_interval_ms=0)
    run.seed_videos([OLD_SLOT_VIDEO, *OTHER_VIDEOS], users=2)

    release_old_heartbeat = run.new_event()
    release_old_attempt = run.new_event()
    release_new_attempt = run.new_event()
    old_heartbeat_refused = run.new_event()
    old_report_refused = run.new_event()
    old_attempt_cancelled = run.new_event()
    old_close_fenced = run.new_event()
    config = SelectorConfig(
        behaviours={
            OLD_SLOT_VIDEO: VideoBehaviour(holds=(release_old_attempt, release_new_attempt))
        },
        fast_retry_seconds=RETRY_SECONDS,
        settings_overrides={
            "worker_slots": 4,
            "lease_ttl_seconds": LEASE_TTL_SECONDS,
            "heartbeat_interval_seconds": HEARTBEAT_INTERVAL_SECONDS,
        },
        stalled_heartbeats={OLD_SLOT_VIDEO: release_old_heartbeat},
        log_watches=(
            ("attempt_no=1) ya no es de este worker; se deja de renovar", old_heartbeat_refused),
            ("attempt_no=1: el intento ya no es de este worker", old_report_refused),
            ("attempt_no=1: lease perdida; intento cancelado", old_attempt_cancelled),
            ("attempt_no=1: perdimos el lease antes de publicar", old_close_fenced),
        ),
    )
    handles, stop_event = run.start_selectors(1, config)
    try:
        # 1-3. El intento 1 se retiene; el reaper lo cierra; otro slot reclama el intento 2.
        run.wait_until(
            "el intento 2 de J abierto",
            lambda: any(
                attempt["attempt_no"] == 2 and attempt["ended_at"] is None
                for attempt in _attempts_of(run, OLD_SLOT_VIDEO)
            ),
            handles,
            STEP_TIMEOUT_SECONDS,
        )
        run.wait_until(
            "los otros tres jobs, terminados por los otros slots",
            lambda: not query_rows(
                run.settings,
                "SELECT 1 FROM acquisition_job WHERE variant_key = ANY(:videos) "
                "AND state <> 'available'",
                {"videos": OTHER_VIDEOS},
            ),
            handles,
            STEP_TIMEOUT_SECONDS,
        )
        first, second = _attempts_of(run, OLD_SLOT_VIDEO)
        assert first["worker_id"] == second["worker_id"], "I19: debe ser el mismo worker_id"
        assert first["ended_at"] is not None and first["error_detail"] == LEASE_EXPIRED_DETAIL
        job = _job_of(run, OLD_SLOT_VIDEO)
        assert job["state"] == "downloading" and job["locked_by"] == second["worker_id"]
        before = _scheduler_snapshot(run)

        # 4a. El latido del slot viejo devuelve `false`.
        release_old_heartbeat.set()
        run.wait_until(
            "el latido del intento 1 rechazado",
            old_heartbeat_refused.is_set,
            handles,
            STEP_TIMEOUT_SECONDS,
        )

        # 4b. El slot viejo despierta. Con F8 su latido ya cancela el intento sin informe ni
        # cierre (camino habitual); si el informe se adelantara al latido, recibiría MLR02.
        # Los dos caminos valen; lo que no vale es que cierre o publique algo.
        release_old_attempt.set()
        run.wait_until(
            "el slot viejo se retira (cancelado por su latido o con MLR02)",
            lambda: (
                old_attempt_cancelled.is_set()
                or old_report_refused.is_set()
                or old_close_fenced.is_set()
            ),
            handles,
            STEP_TIMEOUT_SECONDS,
        )
        assert not old_close_fenced.is_set(), "I19: el slot viejo llegó a intentar el cierre"

        # 5. Con el intento 2 todavía abierto, nada del slot viejo lo ha tocado.
        first, second = _attempts_of(run, OLD_SLOT_VIDEO)
        assert second["attempt_no"] == 2 and second["ended_at"] is None, "I19: cerró el intento 2"
        assert second["scheduler_outcome"] is None, "I19: informó sobre el intento 2"
        assert first["scheduler_outcome"] is None, "I19: el slot viejo informó sobre el intento 1"
        assert first["error_detail"] == LEASE_EXPIRED_DETAIL, "I19: reescribió el cierre del 1"
        job = _job_of(run, OLD_SLOT_VIDEO)
        assert job["state"] == "downloading" and job["locked_by"] == second["worker_id"]
        assert _scheduler_snapshot(run) == before, "I19: el informe viejo movió el planificador"

        renewed, report_sqlstate = asyncio.run(
            _old_slot_identity_probe(run, first["worker_id"], job["id"], first["attempt_no"])
        )
        assert renewed is False, "I19: el intento 1 pudo renovar la lease"
        assert report_sqlstate == ATTEMPT_LOST_SQLSTATE, "I19: el informe del 1 no dio MLR02"
        second = _attempts_of(run, OLD_SLOT_VIDEO)[1]
        assert second["ended_at"] is None and second["scheduler_outcome"] is None

        # El intento nuevo termina bien.
        release_new_attempt.set()
        run.wait_until(
            "todos los jobs terminados",
            lambda: not query_rows(
                run.settings,
                "SELECT 1 FROM acquisition_job WHERE state <> 'available'",
            ),
            handles,
            STEP_TIMEOUT_SECONDS,
        )
    finally:
        for event in (release_old_heartbeat, release_old_attempt, release_new_attempt):
            event.set()
        run.stop_selectors(handles, stop_event)

    first, second = _attempts_of(run, OLD_SLOT_VIDEO)
    assert first["scheduler_outcome"] is None and first["error_class"] == "transient"
    assert second["attempt_no"] == 2 and second["ended_at"] is not None
    assert second["error_class"] is None and second["scheduler_outcome"] == "clean"
    assert _job_of(run, OLD_SLOT_VIDEO)["state"] == "available"
    assert len(run.attempts()) == run.seeded_job_count + 1, "un intento por job, más el segundo de J"
    run.assert_every_active_requester_has_scheduler_state()
