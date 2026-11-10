"""Scheduler Concurrency Gate, pieza G-c1a: I17 parte 1 (el freno), topologías B y A.

Topologías B (4 procesos × 1 slot) y A (1 proceso × 4 slots), fixture `topology`. Cada caso corre `REPETITIONS` veces con los valores del
freno a segundos de `BRAKE_CONFIGURATION` (base 2, bot 3, máximo 8, 3 limpias, olvido grande).

G-c1b (más abajo): el olvido (D-236), `MLR02` bajo carga y la racha de `unavailable`.

Los casos se apoyan en `next_attempt_at` para **apartar** jobs (`hold_jobs`) y soltarlos justo
cuando hace falta, en vez de depender de qué job reclama primero cada proceso. El reloj que
se compara es siempre el de la base (`started_at`, `brake_until`, `clock_timestamp()`).
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from melora.acquisition.worker import _sqlstate

from tests.concurrency.conftest import (
    REPETITIONS,
    SchedulerRepetition,
    bounded_worker_engine,
    peak_overlap,
    query_rows,
)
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

    handles, stop_event = run.start_topology(config)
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

    handles, stop_event = run.start_topology(config)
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

    handles, stop_event = run.start_topology(config)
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

    handles, stop_event = run.start_topology(config)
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


# ---------------------------------------------------------------------------
# G-c1b: olvido (D-236), MLR02 bajo carga y racha de `unavailable`
# ---------------------------------------------------------------------------

NOT_FOUND = "not_found"
FORGETTING_BASE_SECONDS = 4
FORGETTING_DECAY_SECONDS = 2
DUPLICATE_REPORTERS = 2
# Tope de la 0067 para `max_parallel_jobs` (CHECK 1..4): los dos intentos reclamados aparte
# ocupan la mitad, así que los selectores sirven la carga con los otros dos huecos.
MAX_PARALLEL_JOBS = 4
LOAD_JOBS = 16
NOT_FOUND_QUICK = VideoBehaviour(delay_seconds=0.05, failure_class=NOT_FOUND)
CLEAN_QUICK = VideoBehaviour(delay_seconds=0.05)


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i17_forgetting_waits_for_the_end_of_the_brake_and_then_returns_to_the_base_pause(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """D-236: el nivel no se olvida con el freno activo, y la cuenta sale del fin del freno.

    Freno base 4 s y olvido 2 s. Un job da la señal (nivel 1, freno de 4 s). A mitad del
    freno, con la última señal ya a más de 2 s, el nivel sigue en 1; 1 s después del fin
    del freno (menos que el olvido) también; pasados 2 s desde el fin, vuelve a 0. Un
    segundo job, soltado entonces, frena otra vez a la pausa base (4 s, no los 8 s del
    nivel 2) y deja la lista de señales con sólo él.
    """
    run = scheduler_repetition
    run.configure_brake(
        brake_base_s=FORGETTING_BASE_SECONDS,
        brake_max_s=4 * FORGETTING_BASE_SECONDS,
        brake_decay_s=FORGETTING_DECAY_SECONDS,
    )
    first, second = "cc-fail-0", "cc-fail-1"
    run.seed_videos([first, second])
    run.hold_jobs([second])
    config = SelectorConfig(behaviours={first: QUICK_FAILURE, second: QUICK_FAILURE})

    handles, stop_event = run.start_topology(config)
    try:
        braked = run.wait_until(
            "la primera señal frena",
            lambda: (row := run.scheduler_row())["brake_level"] >= 1 and row,
            handles,
        )
        brake_until, first_signal_at = braked["brake_until"], braked["last_signal_at"]
        mid_brake_at = first_signal_at + timedelta(seconds=FORGETTING_DECAY_SECONDS + 0.5)
        during_brake = run.wait_until(
            "mitad del freno, pasado el olvido desde la señal",
            lambda: (row := run.scheduler_row())["db_now"] > mid_brake_at and row,
            handles,
            timeout_seconds=10,
        )
        after_brake_at = brake_until + timedelta(seconds=1)
        before_decay = run.wait_until(
            "1 s tras el fin del freno",
            lambda: (row := run.scheduler_row())["db_now"] > after_brake_at and row,
            handles,
            timeout_seconds=10,
        )
        run.wait_until(
            "olvidado tras el olvido desde el fin del freno",
            lambda: run.scheduler_row()["brake_level"] == 0,
            handles,
            timeout_seconds=10,
        )
        run.release_jobs([second])
        rebraked = run.wait_until(
            "la señal del segundo job frena",
            lambda: (row := run.scheduler_row())["last_signal_at"] > first_signal_at and row,
            handles,
            timeout_seconds=10,
        )
    finally:
        run.stop_selectors(handles, stop_event)

    assert braked["brake_span_s"] == pytest.approx(FORGETTING_BASE_SECONDS, abs=0.01)
    assert during_brake["db_now"] < brake_until, "la muestra de mitad de freno llegó tarde"
    assert during_brake["brake_level"] == 1, (
        f"D-236: olvidó con el freno activo (nivel {during_brake['brake_level']})"
    )
    assert during_brake["brake_signal_jobs"] == [run.job_id_of(first)]
    assert before_decay["db_now"] < brake_until + timedelta(seconds=FORGETTING_DECAY_SECONDS)
    assert before_decay["brake_level"] == 1, (
        "D-236: olvidó antes de brake_decay_s desde el fin del freno "
        f"(nivel {before_decay['brake_level']})"
    )
    assert rebraked["brake_level"] == 1, f"D-236: tras olvidar escaló a {rebraked['brake_level']}"
    assert rebraked["brake_span_s"] == pytest.approx(FORGETTING_BASE_SECONDS, abs=0.01)
    assert rebraked["brake_signal_jobs"] == [run.job_id_of(second)]
    run.assert_every_active_requester_has_scheduler_state()


async def _claim_open_attempts(settings, count: int) -> list[tuple[object, int]]:
    engine = bounded_worker_engine(settings)
    claimed: list[tuple[object, int]] = []
    try:
        for _ in range(count):
            async with engine.begin() as connection:
                rows = (
                    await connection.execute(
                        text("SELECT job_id, attempt_no FROM melora_claim_jobs(:worker, 1, :ttl)"),
                        {"worker": "cc-duplicate-reporter", "ttl": timedelta(minutes=2)},
                    )
                ).all()
            claimed += [(row.job_id, row.attempt_no) for row in rows if row.job_id is not None]
    finally:
        await engine.dispose()
    return claimed


async def _report_twice_at_once(settings, claimed: list[tuple[object, int]]) -> list[list[str]]:
    """Por cada intento, dos informes simultáneos desde dos conexiones: `ok` o el SQLSTATE."""
    engine = bounded_worker_engine(settings)

    async def report(job_id: object, attempt_no: int) -> str:
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text("SELECT melora_scheduler_report(:worker, :job, :attempt, 'neutral')"),
                    {"worker": "cc-duplicate-reporter", "job": job_id, "attempt": attempt_no},
                )
        except DBAPIError as exc:
            return _sqlstate(exc)
        return "ok"

    try:
        results = await asyncio.gather(
            *(report(job_id, attempt_no) for job_id, attempt_no in claimed for _ in range(2))
        )
    finally:
        await engine.dispose()
    return [sorted(results[index : index + 2]) for index in range(0, len(results), 2)]


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i17_no_attempt_gets_two_reports_under_load_and_none_is_left_unreported(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """`MLR02`: un intento recibe un solo informe, y todo intento cerrado tiene el suyo.

    Dos intentos se reclaman con un worker aparte y, ya con los selectores sirviendo
    dieciséis jobs en los dos huecos que quedan del tope de 4, cada uno recibe dos
    informes simultáneos: exactamente uno
    entra y el otro recibe `MLR02`. Con la carga terminada, cada job de los selectores
    tiene un intento cerrado con su `scheduler_outcome` (`clean`) y no hay ningún intento
    cerrado sin informe (aquí nadie vence una lease, así que no interviene el reaper).
    """
    run = scheduler_repetition
    run.configure(max_parallel_jobs=MAX_PARALLEL_JOBS)
    run.seed_videos([f"cc-load-{index}" for index in range(LOAD_JOBS + DUPLICATE_REPORTERS)])
    claimed = asyncio.run(_claim_open_attempts(run.settings, DUPLICATE_REPORTERS))
    assert len(claimed) == DUPLICATE_REPORTERS, f"el worker aparte reclamó {claimed}"

    handles, stop_event = run.start_topology(SelectorConfig())
    try:
        run.wait_until(
            "un selector ya sirve jobs",
            lambda: any(a["worker_id"].startswith("cc-selector") for a in run.attempts()),
            handles,
        )
        race = asyncio.run(_report_twice_at_once(run.settings, claimed))
        run.wait_until(
            "los dieciséis jobs de los selectores terminan",
            lambda: sum(1 for a in run.attempts() if a["ended_at"] is not None) == LOAD_JOBS,
            handles,
            timeout_seconds=40,
        )
    finally:
        run.stop_selectors(handles, stop_event)

    assert race == [["MLR02", "ok"]] * DUPLICATE_REPORTERS, f"MLR02: dobles informes {race}"
    attempts = run.attempts()
    closed = [a for a in attempts if a["ended_at"] is not None]
    assert [a for a in closed if a["scheduler_outcome"] is None] == [], (
        "intento cerrado sin informe"
    )
    assert {a["scheduler_outcome"] for a in closed} == {"clean"}
    assert len({a["job_id"] for a in closed}) == LOAD_JOBS, "un job con dos intentos cerrados"
    still_open = [a for a in attempts if a["ended_at"] is None]
    assert [a["scheduler_outcome"] for a in still_open] == ["neutral"] * DUPLICATE_REPORTERS
    run.assert_every_active_requester_has_scheduler_state()


def _is_reported(run: SchedulerRepetition, video_id: str) -> bool:
    return any(
        a["video_id"] == video_id
        and a["ended_at"] is not None
        and a["scheduler_outcome"] is not None
        for a in run.attempts()
    )


def _run_one_by_one(
    run: SchedulerRepetition, behaviours: dict[str, VideoBehaviour], users: int
) -> list[dict]:
    """Siembra los vídeos (en el orden de `behaviours`), los suelta de uno en uno y devuelve
    la fila del planificador tras el informe de cada uno. El orden de los informes es así
    el del caso, no el que dé el azar de los procesos."""
    videos = list(behaviours)
    run.configure_brake()
    run.seed_videos(videos, users=users)
    run.hold_jobs(videos)
    handles, stop_event = run.start_topology(SelectorConfig(behaviours=behaviours))
    rows: list[dict] = []
    try:
        for video in videos:
            run.release_jobs([video])
            run.wait_until(
                f"el informe de {video}",
                lambda video=video: _is_reported(run, video),
                handles,
                timeout_seconds=15,
            )
            rows.append(run.scheduler_row())
    finally:
        run.stop_selectors(handles, stop_event)
    return rows


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i17_streak_of_unavailable_from_a_single_user_does_not_brake(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Cuatro `unavailable` seguidos de jobs de **un** usuario: la racha se descarta, no frena."""
    run = scheduler_repetition
    rows = _run_one_by_one(
        run, {f"cc-gone-{index}": NOT_FOUND_QUICK for index in range(4)}, users=1
    )

    final = rows[-1]
    assert [row["brake_level"] for row in rows] == [0, 0, 0, 0], (
        f"A-H2: un solo usuario frenó la instancia: {[row['brake_level'] for row in rows]}"
    )
    assert final["brake_until"] is None and final["brake_reason"] is None
    assert len(final["unavailable_streak_jobs"]) == 2, "la racha no se acotó al descartar"
    assert sum(1 for a in run.attempts() if a["error_class"] == NOT_FOUND) == 4
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i17_streak_of_unavailable_from_two_users_brakes_at_the_base_level(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Tres `unavailable` seguidos con **dos** usuarios distintos frenan a nivel base."""
    run = scheduler_repetition
    rows = _run_one_by_one(
        run, {f"cc-gone-{index}": NOT_FOUND_QUICK for index in range(3)}, users=2
    )

    assert [row["brake_level"] for row in rows[:2]] == [0, 0], "frenó antes del tercero"
    assert len(rows[1]["unavailable_streak_jobs"]) == 2
    final = rows[2]
    assert final["brake_level"] == 1, f"A-H2: nivel {final['brake_level']}, esperado 1"
    assert final["brake_reason"] == "unavailable_streak"
    assert final["brake_span_s"] == pytest.approx(BASE_BRAKE_SECONDS, abs=0.01)
    assert final["unavailable_streak_jobs"] == [] and final["brake_signal_jobs"] == []
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i17_a_clean_attempt_in_the_middle_breaks_the_unavailable_streak(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """`unavailable`, `unavailable`, `clean`, `unavailable`, `unavailable` con dos usuarios:
    el `clean` vacía la racha, así que nunca llega a tres y no frena."""
    run = scheduler_repetition
    behaviours = {
        "cc-gone-0": NOT_FOUND_QUICK,
        "cc-gone-1": NOT_FOUND_QUICK,
        "cc-ok-2": CLEAN_QUICK,
        "cc-gone-3": NOT_FOUND_QUICK,
        "cc-gone-4": NOT_FOUND_QUICK,
    }
    rows = _run_one_by_one(run, behaviours, users=2)

    assert len(rows[1]["unavailable_streak_jobs"]) == 2
    assert rows[2]["unavailable_streak_jobs"] == [], "el clean no vació la racha"
    final = rows[4]
    assert [row["brake_level"] for row in rows] == [0] * 5, (
        f"un clean en medio no rompió la racha: {[row['brake_level'] for row in rows]}"
    )
    assert final["brake_until"] is None
    assert len(final["unavailable_streak_jobs"]) == 2
    run.assert_every_active_requester_has_scheduler_state()
