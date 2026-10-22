"""Scheduler Concurrency Gate, pieza G-c1a: I17 parte 1 (el freno), topología B.

Topología B = 4 procesos × 1 slot. Cada caso corre `REPETITIONS` veces con los valores del
freno a segundos de `BRAKE_CONFIGURATION` (base 2, bot 3, máximo 8, 3 limpias, olvido grande).

El olvido, `MLR02` y la racha de `unavailable` son G-c1b y no están aquí.

Los casos se apoyan en `next_attempt_at` para **apartar** jobs (`hold_jobs`) y soltarlos justo
cuando hace falta, en vez de depender de qué job reclama primero cada proceso. El reloj que
se compara es siempre el de la base (`started_at`, `brake_until`, `clock_timestamp()`).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests.concurrency.conftest import REPETITIONS, SchedulerRepetition, peak_overlap, query_rows
from tests.concurrency.selector_process import SelectorConfig, VideoBehaviour

pytestmark = pytest.mark.concurrency

SELECTORS = 4
RATE_LIMITED = "rate_limited"
BASE_BRAKE_SECONDS = 2.0
ESCALATED_BRAKE_SECONDS = 4.0
CLEAN_JOB_SECONDS = 0.4
QUICK_FAILURE = VideoBehaviour(delay_seconds=0.05, failure_class=RATE_LIMITED)


def _ended_attempts(run: SchedulerRepetition, video_id: str) -> list[dict]:
    return [
        attempt
        for attempt in run.attempts()
        if attempt["video_id"] == video_id and attempt["ended_at"] is not None
    ]


def _downloading_count(run: SchedulerRepetition) -> int:
    return query_rows(
        run.settings,
        "SELECT count(*) AS n FROM acquisition_job WHERE state IN ('downloading', 'validating')",
    )[0]["n"]


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i17_base_brake_starts_nothing_before_brake_until_and_absorbs_in_flight_signals(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Tras el primer `rate_limited`, ningún intento nuevo arranca antes de `brake_until`.

    Cuatro intentos en vuelo a la vez (puerta común): dos fallan con `rate_limited` (0,1 s
    y 0,6 s) y dos acaban bien (1,2 s). Ocho jobs más esperan apartados y se sueltan en
    cuanto hay freno. La señal que llega con el freno puesto (D-235) se absorbe: ni sube
    el nivel, ni añade un job a la lista, ni mueve `brake_until`.
    """
    run = scheduler_repetition
    run.configure_brake()
    quick_failure, slow_failure = "cc-fail-quick", "cc-fail-slow"
    in_flight = [quick_failure, slow_failure, "cc-clean-0", "cc-clean-1"]
    later = [f"cc-later-{index}" for index in range(8)]
    run.seed_videos([*in_flight, *later])
    run.hold_jobs(later)
    gate = run.new_event()
    config = SelectorConfig(
        behaviours={
            quick_failure: VideoBehaviour(delay_seconds=0.1, failure_class=RATE_LIMITED),
            slow_failure: VideoBehaviour(delay_seconds=0.6, failure_class=RATE_LIMITED),
            "cc-clean-0": VideoBehaviour(delay_seconds=1.2),
            "cc-clean-1": VideoBehaviour(delay_seconds=1.2),
        },
        start_gate=gate,
    )

    handles, stop_event = run.start_selectors(SELECTORS, config)
    try:
        run.wait_until(
            "los cuatro intentos en vuelo",
            lambda: _downloading_count(run) == len(in_flight),
            handles,
        )
        gate.set()
        braked = run.wait_until(
            "la primera señal frena",
            lambda: (row := run.scheduler_row())["brake_level"] >= 1 and row,
            handles,
        )
        brake_until = braked["brake_until"]
        run.release_jobs(later)
        run.wait_until(
            "termina el intento que da señal con el freno puesto",
            lambda: len(_ended_attempts(run, slow_failure)) == 1,
            handles,
        )
        absorbed = run.scheduler_row()
        run.wait_until(
            "el freno ha vencido y hay margen para que algo arranque",
            lambda: run.scheduler_row()["db_now"] > brake_until + timedelta(seconds=0.5),
            handles,
            timeout_seconds=10,
        )
    finally:
        run.stop_selectors(handles, stop_event)

    assert absorbed["brake_level"] == 1, f"I17: la señal en vuelo escaló a {absorbed['brake_level']}"
    assert len(absorbed["brake_signal_jobs"]) == 1, "I17: la señal absorbida entró en la lista"
    assert absorbed["brake_until"] == brake_until, "I17: la señal absorbida movió brake_until"

    attempts = run.attempts()
    before_brake_until = [a for a in attempts if a["started_at"] < brake_until]
    assert sorted(a["video_id"] for a in before_brake_until) == sorted(in_flight), (
        "I17: arrancó algo distinto de lo que ya estaba en vuelo antes de brake_until: "
        f"{[(a['video_id'], a['started_at']) for a in before_brake_until]}"
    )
    assert all(a["ended_at"] is not None for a in before_brake_until), (
        "D-235: lo que estaba en vuelo con el freno puesto debía terminar"
    )
    assert any(a["video_id"] in later for a in attempts), "tras el freno nada arrancó (caso vacío)"
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i17_recovery_runs_one_attempt_at_a_time_until_three_clean_then_returns_to_the_cap(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Pasado `brake_until`, nunca hay más de 1 intento en vuelo hasta 3 limpias seguidas.

    Un job da la señal con el resto apartado; se sueltan diez limpios (0,4 s cada uno).
    Los tres primeros posteriores al freno van en cadena (cada uno empieza cuando el
    anterior ha terminado); el cuarto en adelante vuelve al tope y se solapan.
    """
    run = scheduler_repetition
    run.configure_brake()
    failing = "cc-fail-0"
    clean = [f"cc-clean-{index}" for index in range(10)]
    run.seed_videos([failing, *clean])
    run.hold_jobs(clean)
    config = SelectorConfig(
        behaviours={
            failing: QUICK_FAILURE,
            **{video: VideoBehaviour(delay_seconds=CLEAN_JOB_SECONDS) for video in clean},
        }
    )

    handles, stop_event = run.start_selectors(SELECTORS, config)
    try:
        braked = run.wait_until(
            "la señal frena",
            lambda: (row := run.scheduler_row())["brake_level"] >= 1 and row,
            handles,
        )
        brake_until = braked["brake_until"]
        run.release_jobs(clean)
        run.wait_until(
            "las diez limpias han terminado",
            lambda: sum(len(_ended_attempts(run, video)) for video in clean) == len(clean),
            handles,
            timeout_seconds=30,
        )
    finally:
        run.stop_selectors(handles, stop_event)

    attempts = run.attempts()
    post = [a for a in attempts if a["started_at"] >= brake_until]
    assert [a["video_id"] for a in attempts if a["started_at"] < brake_until] == [failing], (
        "I17: arrancó una limpia antes de brake_until"
    )
    assert len(post) == len(clean)
    for index in range(3):
        earlier, later = post[index], post[index + 1]
        assert later["started_at"] >= earlier["ended_at"], (
            f"I17: en recuperación el intento {index + 2} arrancó con el {index + 1} en vuelo "
            f"({later['started_at']} < {earlier['ended_at']})"
        )
    peak_after_recovery, _ = peak_overlap(post[3:])
    assert peak_after_recovery >= 2, "I17: tras 3 limpias no volvió al tope"
    assert run.scheduler_row()["brake_level"] == 0, "I17: el nivel no volvió a 0 tras 3 limpias"
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i17_signal_in_recovery_from_another_job_brakes_at_a_higher_level(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Una señal en recuperación de **otro** job, reclamado tras el freno, re-frena a 4 s.

    El primer job frena a nivel 1 (2 s). El segundo está apartado y se suelta con el freno
    puesto: sólo puede reclamarse tras `brake_until`. El primer job se queda en su backoff
    normal (30 s o más), fuera de la ventana, para que no compita en la recuperación.
    """
    run = scheduler_repetition
    run.configure_brake()
    first, second = "cc-fail-0", "cc-fail-1"
    run.seed_videos([first, second])
    run.hold_jobs([second])
    config = SelectorConfig(behaviours={first: QUICK_FAILURE, second: QUICK_FAILURE})

    handles, stop_event = run.start_selectors(SELECTORS, config)
    try:
        braked = run.wait_until(
            "la primera señal frena",
            lambda: (row := run.scheduler_row())["brake_level"] >= 1 and row,
            handles,
        )
        brake_until = braked["brake_until"]
        run.release_jobs([second])
        escalated = run.wait_until(
            "la señal del segundo job escala",
            lambda: (row := run.scheduler_row())["brake_level"] >= 2 and row,
            handles,
            timeout_seconds=15,
        )
    finally:
        run.stop_selectors(handles, stop_event)

    assert braked["brake_level"] == 1
    assert braked["brake_span_s"] == pytest.approx(BASE_BRAKE_SECONDS, abs=0.01)
    assert escalated["brake_level"] == 2, f"I17: nivel {escalated['brake_level']}, esperado 2"
    assert escalated["brake_span_s"] == pytest.approx(ESCALATED_BRAKE_SECONDS, abs=0.01)
    assert set(escalated["brake_signal_jobs"]) == {run.job_id_of(first), run.job_id_of(second)}
    second_attempts = [a for a in run.attempts() if a["video_id"] == second]
    assert len(second_attempts) == 1
    assert second_attempts[0]["started_at"] >= brake_until, "I17: el segundo arrancó con freno"
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i17_repeated_job_only_brakes_at_base_level_without_escalating(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Una señal del **mismo** job (D2-5) frena a nivel base y no escala.

    Un solo job que siempre da `rate_limited`, con reintento rápido: tres intentos, cada
    uno tras el freno del anterior. Con la escalada puesta, el segundo hueco sería de 4 s.
    """
    run = scheduler_repetition
    run.configure_brake()
    repeating = "cc-fail-0"
    run.seed_videos([repeating])
    config = SelectorConfig(behaviours={repeating: QUICK_FAILURE}, fast_retry_seconds=0.1)

    handles, stop_event = run.start_selectors(SELECTORS, config)
    try:
        run.wait_until(
            "tres intentos del mismo job",
            lambda: len(_ended_attempts(run, repeating)) >= 3,
            handles,
            timeout_seconds=20,
        )
        row = run.scheduler_row()
    finally:
        run.stop_selectors(handles, stop_event)

    attempts = _ended_attempts(run, repeating)[:3]
    assert row["brake_level"] == 1, f"I17: el job repetido escaló a {row['brake_level']}"
    assert row["brake_signal_jobs"] == [run.job_id_of(repeating)]
    assert row["brake_span_s"] == pytest.approx(BASE_BRAKE_SECONDS, abs=0.01)
    for earlier, later in zip(attempts, attempts[1:]):
        gap = (later["started_at"] - earlier["ended_at"]).total_seconds()
        assert BASE_BRAKE_SECONDS - 0.2 <= gap <= ESCALATED_BRAKE_SECONDS - 0.5, (
            f"I17: hueco de {gap:.2f} s entre intentos del mismo job (base {BASE_BRAKE_SECONDS})"
        )
    run.assert_every_active_requester_has_scheduler_state()
