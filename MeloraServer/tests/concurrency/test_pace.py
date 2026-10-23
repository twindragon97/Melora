"""Scheduler Concurrency Gate, pieza G-a: I3 (tope) e I16 (ritmo), topologías B y A.

Topologías B (4 procesos × 1 slot) y A (1 proceso × 4 slots), fixture `topology`. Cada invariante corre `REPETITIONS` veces.
"""

from __future__ import annotations

import pytest

from tests.concurrency.conftest import REPETITIONS, SchedulerRepetition, peak_overlap

pytestmark = pytest.mark.concurrency

USERS = 4
FIRST_ATTEMPT_WINDOW_SECONDS = 2.0


@pytest.mark.parametrize("repetition", range(REPETITIONS))
@pytest.mark.parametrize("max_parallel_jobs", [4, 2], ids=["K4", "K2"])
def test_i3_never_more_attempts_in_flight_than_max_parallel_jobs(
    scheduler_repetition: SchedulerRepetition, max_parallel_jobs: int, repetition: int
) -> None:
    """I3: con intervalo 0 y muchos más jobs que K, los intentos solapados nunca pasan de K.

    K4 es la configuración del Gate (4 selectores, K = 4): el tope se alcanza y se
    alcanza en <= 2 s. K2 aprieta el tope por debajo del número de selectores, que es
    lo único que lo hace discriminar en la topología B (con K = selectores el tope no
    puede romperse por falta de procesos).
    """
    run = scheduler_repetition
    run.configure(max_parallel_jobs=max_parallel_jobs, start_interval_ms=0)
    run.seed(users=USERS, jobs_per_user=6)

    run.run_topology_until_drained()

    attempts = run.attempts()
    assert len(attempts) == run.seeded_job_count, "un intento por job"
    assert all(attempt["ended_at"] is not None for attempt in attempts)
    peak, peak_at = peak_overlap(attempts)
    assert peak <= max_parallel_jobs, f"I3: {peak} solapados con tope {max_parallel_jobs}"
    assert peak == max_parallel_jobs, f"I3: el tope {max_parallel_jobs} no se alcanzó ({peak})"
    reached_after = (peak_at - attempts[0]["started_at"]).total_seconds()
    assert reached_after <= FIRST_ATTEMPT_WINDOW_SECONDS, f"I3: el tope tardó {reached_after:.2f} s"
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i16_consecutive_starts_respect_the_start_interval(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """I16: con intervalo de 300 ms (±25 %), dos arranques consecutivos distan >= 225 ms.

    Los arranques son los `job_attempt.started_at` de todos los selectores, ordenados.
    Además (I3, segunda cláusula) el k-ésimo arranque no pasa de primero + k*X*1,25 + 2 s.
    """
    interval_ms = 300
    run = scheduler_repetition
    run.configure(max_parallel_jobs=4, start_interval_ms=interval_ms)
    run.seed(users=USERS, jobs_per_user=3)

    run.run_topology_until_drained()

    starts = [attempt["started_at"] for attempt in run.attempts()]
    assert len(starts) == run.seeded_job_count
    minimum_gap = interval_ms * 0.75 / 1000
    for earlier, later in zip(starts, starts[1:]):
        gap = (later - earlier).total_seconds()
        assert gap >= minimum_gap, f"I16: arranques a {gap * 1000:.0f} ms (mín {minimum_gap * 1000:.0f})"
    for k, started_at in enumerate(starts):
        late_by = (started_at - starts[0]).total_seconds() - (k * interval_ms * 1.25 / 1000 + 2.0)
        assert late_by <= 0, f"I3: el arranque {k} llegó {late_by:.2f} s tarde"
    run.assert_every_active_requester_has_scheduler_state()
