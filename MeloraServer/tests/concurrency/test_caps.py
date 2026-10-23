"""Scheduler Concurrency Gate, pieza G-i: I4 (tope por usuario) e I5 (sin inanición), topologías B y A.

Topologías B (4 procesos × 1 slot) y A (1 proceso × 4 slots), fixture `topology`. Cada caso corre `REPETITIONS` veces.

El tope por usuario no es una columna: es `max(1, floor(cap * per_user_slot_share))`
(`melora_claim_jobs`, 0037). Para fijarlo en 1 con `cap` slots se ajusta la cuota.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from tests.concurrency.conftest import REPETITIONS, SchedulerRepetition, query_rows
from tests.concurrency.selector_process import SelectorConfig, VideoBehaviour

pytestmark = pytest.mark.concurrency

PER_USER_CAP = 1
BUSY_USER_JOBS = 30
SMALL_USER_JOBS = 10
#: El usuario 1 llega con mucho uso previo (`V_u` alto): por `V_u` solo, el usuario 0
#: ganaría todas las reclamaciones y ocuparía los 4 slots con el 1 esperando. Lo único que
#: se lo impide es el tope por usuario, así que sin él la prueba se pone roja.
SMALL_USER_VIRTUAL_TIME = 1000.0
#: El usuario 0 tiene jobs largos y el 1 cortos.
BUSY_USER_JOB_SECONDS = 0.3
SMALL_USER_JOB_SECONDS = 0.01
STARVATION_QUEUE_JOBS = 2000
ATTEMPTS_BEFORE_ARRIVAL = 8
STEP_DEADLINE_SECONDS = 30.0
#: `job_attempt.ended_at` es `now()` de la transacción que cierra el intento, o sea su
#: INICIO; el job sale de «en vuelo» al confirmar, unos milisegundos después (publicar el
#: audio, registrar el evento). Medido: la reclamación siguiente puede caer 1-3 ms después
#: de un `ended_at` y aún ver al usuario en su tope. Al decidir si otro usuario estaba bajo
#: tope se concede este margen; sólo hace la afirmación más permisiva en ese punto.
RELEASE_GRACE = timedelta(milliseconds=100)
LATE_VIDEO_ID = "cc-1-late"


def _user_of(attempt: dict) -> str:
    """`cc-{usuario}-{n}` -> `{usuario}` (un solicitante por job en estas fixtures)."""
    return attempt["video_id"].split("-")[1]


def _in_flight_at(
    attempts: list[dict],
    user: str,
    instant: datetime,
    *,
    before: bool = False,
    release_grace: timedelta = timedelta(0),
) -> int:
    """Intentos de `user` con `started_at <= instant < ended_at` (intervalo semiabierto).

    Con `before`, los que arrancan justo en `instant` no cuentan (`started_at < instant`).
    `release_grace` alarga el final del intervalo (ver `RELEASE_GRACE`).
    """
    return sum(
        1
        for attempt in attempts
        if _user_of(attempt) == user
        and (attempt["started_at"] < instant if before else attempt["started_at"] <= instant)
        and (attempt["ended_at"] is None or attempt["ended_at"] + release_grace > instant)
    )


def _other_user_has_head_under_the_cap(attempts: list[dict], user: str, instant: datetime) -> bool:
    """Otro usuario tiene una cabeza que el tope no excluye en `instant`.

    Todos los jobs se siembran elegibles a la vez y cada uno hace un único intento, así
    que «tiene cabeza» equivale a «le queda un `started_at` posterior»; y está bajo el
    tope si sus intentos en vuelo en ese instante (sin contar los que arrancan en él)
    son menos que el tope. Ésta es la condición de la relajación (ADR-0005 §5.10): el
    tope sólo cede si NINGUNA cabeza está bajo tope.
    """
    other_users = {_user_of(attempt) for attempt in attempts} - {user}
    return any(
        any(_user_of(a) == other and a["started_at"] > instant for a in attempts)
        and _in_flight_at(attempts, other, instant, before=True, release_grace=RELEASE_GRACE)
        < PER_USER_CAP
        for other in other_users
    )


def _timeline(attempts: list[dict]) -> str:
    """`video: inicio-fin` en ms desde el primer arranque, para el mensaje de un fallo."""
    origin = attempts[0]["started_at"]
    return "; ".join(
        f"{attempt['video_id']}: {(attempt['started_at'] - origin).total_seconds() * 1000:.0f}"
        f"-{(attempt['ended_at'] - origin).total_seconds() * 1000:.0f}"
        for attempt in attempts
    )


def _attempt_count(run: SchedulerRepetition) -> int:
    return query_rows(run.settings, "SELECT count(*) AS n FROM job_attempt")[0]["n"]


def _late_job_attempted(run: SchedulerRepetition) -> bool:
    return bool(
        query_rows(
            run.settings,
            "SELECT 1 FROM job_attempt AS attempt "
            "JOIN acquisition_job AS job ON job.id = attempt.job_id "
            "WHERE job.variant_key = :video_id",
            {"video_id": LATE_VIDEO_ID},
        )
    )


@pytest.mark.parametrize("repetition", range(REPETITIONS))
@pytest.mark.parametrize(
    ("max_parallel_jobs", "per_user_slot_share"),
    [(4, 0.25), (3, 0.34)],
    ids=["K4", "K3"],
)
def test_i4_no_user_exceeds_the_per_user_cap_while_another_user_has_a_head(
    scheduler_repetition: SchedulerRepetition,
    max_parallel_jobs: int,
    per_user_slot_share: float,
    repetition: int,
) -> None:
    """I4: con tope 1 por usuario, nadie lo supera mientras otro usuario tenga cabeza.

    El usuario 0 tiene muchos jobs y poco uso previo; el 1, pocos y mucho uso previo
    (`V_u` alto). Se reconstruyen por intervalos
    `[started_at, ended_at)` de `job_attempt` los intentos en vuelo de cada usuario en
    cada arranque.

    La relajación (ADR-0005 §5.10) NO es un fallo: el tope cede cuando ninguna cabeza
    está bajo tope (los dos usuarios en su tope, o el otro sin cabeza), porque si no los
    slots quedarían ociosos. Por eso la afirmación es «un usuario sólo supera el tope si
    ningún otro usuario con cabeza estaba bajo tope». Y se afirma explícitamente que la
    relajación ocurre tras agotarse las cabezas del usuario 1.
    """
    run = scheduler_repetition
    run.configure(
        max_parallel_jobs=max_parallel_jobs,
        per_user_slot_share=per_user_slot_share,
        start_interval_ms=0,
    )
    run.seed_job_counts([BUSY_USER_JOBS, SMALL_USER_JOBS])
    run.set_virtual_time(1, SMALL_USER_VIRTUAL_TIME)
    behaviours = {
        f"cc-0-{n}": VideoBehaviour(delay_seconds=BUSY_USER_JOB_SECONDS)
        for n in range(BUSY_USER_JOBS)
    } | {
        f"cc-1-{n}": VideoBehaviour(delay_seconds=SMALL_USER_JOB_SECONDS)
        for n in range(SMALL_USER_JOBS)
    }

    run.run_topology_until_drained(SelectorConfig(behaviours=behaviours))

    attempts = run.attempts()
    assert len(attempts) == run.seeded_job_count, "un intento por job"
    assert all(attempt["ended_at"] is not None for attempt in attempts)

    for attempt in attempts:
        user = _user_of(attempt)
        started_at = attempt["started_at"]
        in_flight = _in_flight_at(attempts, user, started_at)
        if in_flight > PER_USER_CAP:
            assert not _other_user_has_head_under_the_cap(attempts, user, started_at), (
                f"I4: el usuario {user} tiene {in_flight} en vuelo con tope {PER_USER_CAP} "
                f"al arrancar {attempt['video_id']} y otro usuario tenía cabeza bajo tope. "
                f"Intentos (ms): {_timeline(attempts)}"
            )

    last_small_user_start = max(
        attempt["started_at"] for attempt in attempts if _user_of(attempt) == "1"
    )
    relaxed_in_flight = max(
        _in_flight_at(attempts, "0", attempt["started_at"])
        for attempt in attempts
        if _user_of(attempt) == "0" and attempt["started_at"] > last_small_user_start
    )
    assert relaxed_in_flight > PER_USER_CAP, (
        "I4: sin otro usuario con cabeza el tope se relaja y el usuario 0 debía superarlo "
        f"(máximo {relaxed_in_flight})"
    )
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i5_a_late_user_is_claimed_while_a_two_thousand_job_queue_is_running(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """I5: A con 2 000 jobs en cola; B inserta 1 con A ya en marcha. B se reclama en
    <= (usuarios activos + K) reclamaciones tras la inserción y A sigue con cola.

    No se descargan los 2 000: se para en cuanto B arranca (o en cuanto se supera la
    cota, que es el fallo). Con un orden por antigüedad global B, el más nuevo, iría
    detrás de los 2 000.
    """
    active_users = 2
    max_parallel_jobs = 4
    claim_bound = active_users + max_parallel_jobs
    run = scheduler_repetition
    # Cuota por usuario = 1: el tope por usuario (I4) no puede ser lo que salve a B; sólo
    # el orden por cabezas y `V_u` lo hace.
    run.configure(max_parallel_jobs=max_parallel_jobs, per_user_slot_share=1.0, start_interval_ms=0)
    run.seed_job_counts([STARVATION_QUEUE_JOBS, 0])

    handles, stop_event = run.start_topology(SelectorConfig())
    try:
        run.wait_until(
            "el usuario A en marcha",
            lambda: _attempt_count(run) >= ATTEMPTS_BEFORE_ARRIVAL,
            handles,
            STEP_DEADLINE_SECONDS,
        )
        # Recuento previo a la inserción: las reclamaciones entre éste y la confirmación
        # cuentan como «tras la llegada», así que la cota se aplica con algo menos de holgura.
        attempts_before = _attempt_count(run)
        run.insert_job(1, LATE_VIDEO_ID)
        run.wait_until(
            "B reclamado o cota superada",
            lambda: _late_job_attempted(run) or _attempt_count(run) - attempts_before > claim_bound,
            handles,
            STEP_DEADLINE_SECONDS,
        )
        late_claimed = _late_job_attempted(run)
        claims_since_arrival = _attempt_count(run) - attempts_before
        queued_for_a = query_rows(
            run.settings,
            "SELECT count(*) AS n FROM acquisition_job WHERE state = 'queued' "
            "AND variant_key LIKE 'cc-0-%'",
        )[0]["n"]
    finally:
        run.stop_selectors(handles, stop_event)

    assert late_claimed, (
        f"I5: B no se reclamó en {claim_bound} reclamaciones tras llegar "
        f"({claims_since_arrival} reclamaciones desde entonces)"
    )
    # `claims_since_arrival` incluye la propia de B y quizá alguna posterior hasta que se
    # observó; la cota del ADR cuenta hasta la de B, así que se deja una de margen.
    assert claims_since_arrival <= claim_bound + 1, (
        f"I5: {claims_since_arrival} reclamaciones hasta B, cota {claim_bound}"
    )
    assert queued_for_a > STARVATION_QUEUE_JOBS - 200, (
        f"I5: B debía adelantar a la cola de A, que ya iba por {queued_for_a} en cola"
    )
    run.assert_every_active_requester_has_scheduler_state()
