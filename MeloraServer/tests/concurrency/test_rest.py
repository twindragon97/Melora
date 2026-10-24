"""Scheduler Concurrency Gate, pieza G-g1: I7, I8, I9, I10 e I11, topologías B y A.

Textos: ADR-0005 §15 (tabla de invariantes) adaptados por ADR-0028 §8.

- **I7** un job compartido cobra exactamente una vez a cada solicitante `active` en el momento del
  claim. Dos casos: (a) los solicitantes se suman a jobs *retenidos* mientras los selectores
  reclaman otros (siembra en tubería, así la instantánea de cada job es conocida y la
  afirmación es exacta) y (b) un solicitante que se suma a un job ya en vuelo no paga (ADR-0005
  §5.3, corolario). Lo que ADR-0028 §8 (fila I6) deja a «una unitaria SQL de 0036» es la
  semántica de la instantánea con cambios *durante* el claim; aquí no se intenta atribuirla.
  `virtual_time` se afirma en **diferencias** respecto del mínimo: la renormalización
  (`A = ∅`, ADR-0028 §3.3) resta el mínimo a todos al final y es legítima.
- **I8** pausar y reanudar en bucle no mejora la cuota. El usuario 0 empieza `HEAD_START` por
  delante; si re-anclarse pudiera *bajar* su reloj, saldría antes de que el usuario 1 le alcance.
- **I9** la cuota `max_active_requests_per_user` es un ajuste de Python (D-231: no hay cuota en
  producción), así que se fija en `AcquisitionSettings`. No hay selectores: la topología no
  interviene y la fixture repite igualmente el caso en B y A.
- **I10** un selector que muere con el advisory lock de la clave 4 tomado no detiene la cola. La
  muerte del cliente libera también un lock de sesión, así que `kill` no distingue
  `pg_advisory_xact_lock` de `pg_advisory_lock`: lo que se prueba es el tiempo acotado y que los
  selectores vivos sobrevivan a la espera (`lock_timeout` de 5 s de la función → `55P03`).
- **I11** vencimiento de lease recuperado por los *reapers de los selectores reales*, que
  compiten entre sí (en B son cuatro). Se solapa con la inyección 2 de I6 (`test_charge.py`), que
  usa un reaper llamado a mano; aquí se añade la carrera entre reapers y reclamaciones.
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from datetime import timedelta

import pytest

from sqlalchemy import text

from melora.acquisition.models import RequesterOrigin
from melora.acquisition.service import ActiveRequestQuotaExceededError, AcquisitionService
from melora.acquisition.settings import AcquisitionSettings
from tests.concurrency.conftest import (
    _UNFINISHED_JOB_STATES,
    REPETITIONS,
    USER_PREFIX,
    SchedulerRepetition,
    SelectorFleet,
    bounded_owner_engine,
    bounded_worker_engine,
    query_rows,
    run_sql,
)
from tests.concurrency.selector_process import SelectorConfig, VideoBehaviour
from tests.concurrency.test_caps import (
    PER_USER_CAP,
    _in_flight_at,
    _other_user_has_head_under_the_cap,
    _timeline,
    _user_of,
)
from tests.concurrency.test_charge import (
    _CLAIM_SQL,
    _claim_in_transaction,
    _wait_until,
    assert_charge_equals_confirmed_claims,
)
from tests.concurrency.test_pauses import _app_engine, _pause, _resume, _user_id

pytestmark = pytest.mark.concurrency

STEP_TIMEOUT_SECONDS = 40.0

I7_USERS = 4
I7_SHARED_JOBS = 12

HEAD_START = 10
I8_JOBS_PER_USER = 30
I8_JOB_SECONDS = 0.2
I8_MIN_PAUSE_CYCLES = 3

I9_QUOTA = 3
I9_REQUESTS_PER_USER = 8

I10_QUIET_SECONDS = 6.5  # por encima del `lock_timeout` de 5 s de `melora_claim_jobs`
I10_RECOVERY_SECONDS = 10.0

I11_LEASE_SECONDS = 2
I11_HUNG_CLAIMS = 2


# ---------------------------------------------------------------------------
# Lecturas comunes
# ---------------------------------------------------------------------------


def _unfinished_jobs(run: SchedulerRepetition) -> int:
    return query_rows(
        run.settings,
        f"SELECT count(*) AS n FROM acquisition_job WHERE state IN {_UNFINISHED_JOB_STATES}",
    )[0]["n"]


def _charge_rows(run: SchedulerRepetition) -> dict[str, dict]:
    """`username -> {claims_charged, virtual_time}` de los usuarios de la fixture."""
    rows = query_rows(
        run.settings,
        "SELECT app_user.username, state_row.claims_charged, state_row.virtual_time "
        "FROM user_scheduler_state AS state_row JOIN app_user ON app_user.id = state_row.user_id "
        "WHERE app_user.username LIKE :prefix ORDER BY app_user.username",
        {"prefix": f"{USER_PREFIX}%"},
    )
    return {row["username"]: row for row in rows}


def _username(user_index: int) -> str:
    return f"{USER_PREFIX}user-{user_index}"


def _requester_counts(run: SchedulerRepetition) -> dict[str, int]:
    rows = query_rows(
        run.settings,
        "SELECT app_user.username, count(*) AS n FROM job_requester AS requester "
        "JOIN app_user ON app_user.id = requester.user_id GROUP BY app_user.username",
    )
    return {row["username"]: row["n"] for row in rows}


def _assert_alive(handles: list) -> None:
    dead = [handle.pid for handle in handles if not handle.process.is_alive()]
    if dead:
        pytest.fail(f"un selector murió solo (pid {dead})")


def _add_requesters(run: SchedulerRepetition, video_id: str, user_indexes: list[int]) -> None:
    run_sql(
        run.settings,
        [
            (
                "INSERT INTO job_requester (id, job_id, user_id, origin, state, requested_at) "
                "SELECT gen_random_uuid(), job.id, app_user.id, 'explicit_download', 'active', now() "
                "FROM acquisition_job AS job, app_user "
                "WHERE job.variant_key = :video AND app_user.username = ANY(:names)",
                {"video": video_id, "names": [_username(index) for index in user_indexes]},
            )
        ],
    )


def _assert_one_attempt_per_job(run: SchedulerRepetition) -> None:
    per_job: dict[uuid.UUID, int] = {}
    for attempt in run.attempts():
        per_job[attempt["job_id"]] = per_job.get(attempt["job_id"], 0) + 1
    assert len(per_job) == run.seeded_job_count, (
        f"se esperaba un intento en cada uno de {run.seeded_job_count} jobs, "
        f"hay intentos en {len(per_job)}"
    )
    assert set(per_job.values()) == {1}, f"doble reclamación: {sorted(per_job.values())}"


# ---------------------------------------------------------------------------
# I7
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i7_every_active_requester_is_charged_exactly_once_while_others_join(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Jobs con 2-4 solicitantes que se suman uno a uno mientras los selectores reclaman otros
    jobs: al final cada usuario ha pagado exactamente una vez por cada job del que era solicitante.

    Los jobs compartidos se retienen (`next_attempt_at`) hasta tener todos sus solicitantes; un
    trabajo «ancla» retenido por usuario lo mantiene en `A` toda la ejecución, de modo que no hay
    re-anclajes que muevan `V_u` y se pueda afirmar `virtual_time`.
    """
    run = scheduler_repetition
    run.configure(per_user_slot_share=1.0)
    anchors = [f"cc-anchor-{index}" for index in range(I7_USERS)]
    shared = [f"cc-shared-{index}" for index in range(I7_SHARED_JOBS)]
    run.seed_videos(anchors + shared, users=I7_USERS)
    run.hold_jobs(anchors + shared)
    rng = random.Random(repetition)

    handles, stop_event = run.start_topology()
    try:
        for index, video in enumerate(shared):
            owner = (len(anchors) + index) % I7_USERS
            others = [user for user in range(I7_USERS) if user != owner]
            _add_requesters(run, video, rng.sample(others, rng.randint(1, 3)))
            run.release_jobs([video])
            time.sleep(rng.uniform(0.0, 0.03))
        run.release_jobs(anchors)
        run.wait_until(
            "que se vacíe la cola",
            lambda: _unfinished_jobs(run) == 0,
            handles,
            STEP_TIMEOUT_SECONDS,
        )
    finally:
        run.stop_selectors(handles, stop_event)

    _assert_one_attempt_per_job(run)
    expected = _requester_counts(run)
    charges = _charge_rows(run)
    assert sum(expected.values()) > run.seeded_job_count, "ningún job quedó compartido"
    for username, requested in expected.items():
        assert charges[username]["claims_charged"] == requested, (
            f"I7: {username} es solicitante de {requested} jobs y pagó "
            f"{charges[username]['claims_charged']} veces"
        )
    lowest_virtual_time = min(row["virtual_time"] for row in charges.values())
    lowest_charged = min(row["claims_charged"] for row in charges.values())
    for username, row in charges.items():
        assert row["virtual_time"] - lowest_virtual_time == pytest.approx(
            row["claims_charged"] - lowest_charged
        ), f"I7: V de {username} no sigue a sus cobros ({row})"
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i7_a_requester_who_joins_a_job_in_flight_does_not_pay(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """ADR-0005 §5.3, corolario: quien se suma a un job ya en `downloading` no paga; los tres
    solicitantes del momento del claim pagan una vez cada uno y a la par."""
    run = scheduler_repetition
    run.configure(per_user_slot_share=1.0)
    video = "cc-inflight-0"
    run.seed_videos([video], users=4)
    _add_requesters(run, video, [1, 2])
    track_id = query_rows(
        run.settings, "SELECT id FROM track WHERE variant_key = :video", {"video": video}
    )[0]["id"]
    joiner_id = _user_id(run, 3)
    gate = run.new_event()

    handles, stop_event = run.start_topology(SelectorConfig(start_gate=gate))
    try:
        run.wait_until(
            "que el job esté en vuelo",
            lambda: query_rows(
                run.settings,
                "SELECT 1 AS up FROM acquisition_job WHERE variant_key = :video "
                "AND state IN ('downloading', 'validating')",
                {"video": video},
            ),
            handles,
            STEP_TIMEOUT_SECONDS,
        )

        async def join() -> None:
            engine = _app_engine(run.settings)
            try:
                await AcquisitionService(engine=engine, settings=AcquisitionSettings()).ensure_playable(
                    track_id=track_id,
                    variant_key=video,
                    user_id=joiner_id,
                    origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
                )
            finally:
                await engine.dispose()

        asyncio.run(join())
        gate.set()
        run.wait_until(
            "que termine el job",
            lambda: _unfinished_jobs(run) == 0,
            handles,
            STEP_TIMEOUT_SECONDS,
        )
    finally:
        gate.set()
        run.stop_selectors(handles, stop_event)

    assert _requester_counts(run) == {_username(index): 1 for index in range(4)}, (
        "el cuarto usuario no llegó a ser solicitante del job en vuelo"
    )
    _assert_one_attempt_per_job(run)
    charges = _charge_rows(run)
    assert [charges[_username(index)]["claims_charged"] for index in range(4)] == [1, 1, 1, 0]
    assert len({charges[_username(index)]["virtual_time"] for index in range(3)}) == 1, (
        "I7: los tres solicitantes del claim deben pagar a la par"
    )
    run.assert_every_active_requester_has_scheduler_state()


# ---------------------------------------------------------------------------
# I8
# ---------------------------------------------------------------------------


def _user_has_unfinished_jobs(run: SchedulerRepetition, user_index: int) -> bool:
    return bool(
        query_rows(
            run.settings,
            "SELECT 1 AS pending FROM acquisition_job "
            f"WHERE variant_key LIKE :prefix AND state IN {_UNFINISHED_JOB_STATES} LIMIT 1",
            {"prefix": f"cc-{user_index}-%"},
        )
    )


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i8_pausing_and_resuming_in_a_loop_does_not_improve_the_share(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """El usuario 0 empieza `HEAD_START` por delante en `V` y pausa/reanuda sin parar. Mientras al
    usuario 1 le queden jobs, la reclamación número `m` del usuario 0 exige que el 1 haya recibido
    al menos `HEAD_START + m - 1` (su `V` nunca bajó): re-anclarse es `max`, no un reinicio."""
    run = scheduler_repetition
    run.configure(per_user_slot_share=1.0)
    run.seed(users=2, jobs_per_user=I8_JOBS_PER_USER)
    run.set_virtual_time(0, float(HEAD_START))
    behaviours = {
        f"cc-{user}-{index}": VideoBehaviour(delay_seconds=I8_JOB_SECONDS)
        for user in range(2)
        for index in range(I8_JOBS_PER_USER)
    }

    cycles = 0
    deadline = time.monotonic() + STEP_TIMEOUT_SECONDS
    handles, stop_event = run.start_topology(SelectorConfig(behaviours=behaviours))
    try:
        while _user_has_unfinished_jobs(run, 1):
            _assert_alive(handles)
            assert time.monotonic() < deadline, "plazo vencido pausando y reanudando"
            _pause(run, 0)
            time.sleep(0.02)
            _resume(run, 0)
            cycles += 1
            time.sleep(0.02)
        run.wait_until(
            "que se vacíe la cola",
            lambda: _unfinished_jobs(run) == 0,
            handles,
            STEP_TIMEOUT_SECONDS,
        )
    finally:
        run.stop_selectors(handles, stop_event)

    assert cycles >= I8_MIN_PAUSE_CYCLES, f"sólo {cycles} ciclos de pausa: la prueba no ejercita nada"
    attempts = run.attempts()
    user_one = [a["started_at"] for a in attempts if a["video_id"].startswith("cc-1-")]
    user_zero = [a["started_at"] for a in attempts if a["video_id"].startswith("cc-0-")]
    last_user_one = max(user_one)
    for started_at in user_zero:
        if started_at >= last_user_one:
            continue  # el usuario 1 ya no compite
        earlier_zero = sum(1 for other in user_zero if other < started_at)
        user_one_before = sum(1 for other in user_one if other <= started_at)
        assert user_one_before >= HEAD_START + earlier_zero, (
            f"I8: el usuario 0 recibió su reclamación {earlier_zero + 1} cuando el 1 llevaba "
            f"{user_one_before} (debía llevar ≥ {HEAD_START + earlier_zero}), tras {cycles} pausas"
        )
    run.assert_every_active_requester_has_scheduler_state()


# ---------------------------------------------------------------------------
# I9
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i9_simultaneous_requests_of_one_user_never_exceed_the_quota(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Dos usuarios lanzan a la vez `I9_REQUESTS_PER_USER` peticiones (`ensure_playable`) cada
    uno con cuota `I9_QUOTA`: cada uno acaba con exactamente la cuota de solicitudes activas y el
    resto rechazadas. El otro usuario no consume la cuota del primero."""
    run = scheduler_repetition
    run.configure()
    videos = [f"cc-q-{index}" for index in range(2 * I9_REQUESTS_PER_USER)]
    run.seed_videos(videos, users=2)
    track_of = {
        row["variant_key"]: row["id"]
        for row in query_rows(run.settings, "SELECT id, variant_key FROM track")
    }
    run_sql(
        run.settings,
        [
            ("DELETE FROM job_requester", None),
            ("DELETE FROM acquisition_job", None),
        ],
    )
    user_ids = [_user_id(run, 0), _user_id(run, 1)]

    async def request_all() -> list:
        engine = _app_engine(run.settings)
        try:
            service = AcquisitionService(
                engine=engine, settings=AcquisitionSettings(max_active_requests_per_user=I9_QUOTA)
            )
            return await asyncio.gather(
                *(
                    service.ensure_playable(
                        track_id=track_of[video],
                        variant_key=video,
                        user_id=user_ids[index % 2],
                        origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
                    )
                    for index, video in enumerate(videos)
                ),
                return_exceptions=True,
            )
        finally:
            await engine.dispose()

    results = asyncio.run(request_all())

    unexpected = [r for r in results if isinstance(r, BaseException) and not isinstance(r, ActiveRequestQuotaExceededError)]
    assert not unexpected, f"I9: fallo que no es de cuota: {unexpected!r}"
    for user_index in range(2):
        own = [result for index, result in enumerate(results) if index % 2 == user_index]
        rejected = [r for r in own if isinstance(r, ActiveRequestQuotaExceededError)]
        assert len(rejected) == I9_REQUESTS_PER_USER - I9_QUOTA, (
            f"I9: usuario {user_index}: {len(rejected)} rechazadas de {len(own)}"
        )
    active = query_rows(
        run.settings,
        "SELECT app_user.username, count(*) AS n FROM job_requester AS requester "
        "JOIN app_user ON app_user.id = requester.user_id WHERE requester.state = 'active' "
        "GROUP BY app_user.username",
    )
    assert {row["username"]: row["n"] for row in active} == {
        _username(0): I9_QUOTA,
        _username(1): I9_QUOTA,
    }, f"I9: solicitudes activas por usuario: {active}"


# ---------------------------------------------------------------------------
# I10
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i10_killing_the_holder_of_the_claim_lock_does_not_stop_the_queue(
    scheduler_repetition: SchedulerRepetition, selector_fleet: SelectorFleet, repetition: int
) -> None:
    """La trampa reclama y retiene la clave 4 con la transacción abierta. Con selectores reales
    vivos no se reclama nada (y sobreviven a su `55P03`); al matarla, la cola sigue en tiempo
    acotado y el job de la trampa lo reclama un selector, una sola vez y cobrado una sola vez."""
    run = scheduler_repetition
    run.configure()
    run.seed(users=4, jobs_per_user=3)

    trap, claimed_count, backend_pid, ready_event = selector_fleet.start_trap()
    assert ready_event.wait(15.0), "la trampa no llegó a reclamar"
    assert claimed_count.value == 1
    holding = query_rows(
        run.settings,
        "SELECT 1 AS held FROM pg_locks WHERE locktype = 'advisory' AND classid = 4 "
        "AND objid = 0 AND granted AND pid = :pid",
        {"pid": backend_pid.value},
    )
    assert holding, "la trampa no tiene tomada la clave 4: la prueba sería vacía"

    handles, stop_event = run.start_topology()
    try:
        quiet_until = time.monotonic() + I10_QUIET_SECONDS
        while time.monotonic() < quiet_until:
            _assert_alive(handles)
            assert run.attempts() == [], "se reclamó con la clave 4 en manos de la trampa"
            time.sleep(0.25)

        trap.kill()
        killed_at = time.monotonic()
        run.wait_until(
            "la primera reclamación tras la muerte",
            lambda: bool(run.attempts()),
            handles,
            I10_RECOVERY_SECONDS,
        )
        assert time.monotonic() - killed_at <= I10_RECOVERY_SECONDS
        run.wait_until(
            "que se vacíe la cola",
            lambda: _unfinished_jobs(run) == 0,
            handles,
            STEP_TIMEOUT_SECONDS,
        )
    finally:
        run.stop_selectors(handles, stop_event)

    _assert_one_attempt_per_job(run)
    assert all(a["worker_id"].startswith("cc-selector-") for a in run.attempts())
    rows = assert_charge_equals_confirmed_claims(run)
    assert sum(row["claims_charged"] for row in rows) == run.seeded_job_count
    run.assert_every_active_requester_has_scheduler_state()


# ---------------------------------------------------------------------------
# I11
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i11_lease_expiry_recovered_by_racing_reapers_charges_each_claim_once(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Dos reclamaciones confirmadas cuyo lease (2 s) vence sin que nadie las ejecute. Los
    selectores reales las recuperan con sus reapers (en B, cuatro compitiendo) y las vuelven a
    reclamar: cada job colgado acaba con exactamente dos intentos (el primero cerrado) y cada
    reclamación cobrada una vez: ni se cobra la recuperación ni se pierde el cobro del reintento."""
    run = scheduler_repetition
    run.configure()
    run.seed(users=4, jobs_per_user=3)

    for _ in range(I11_HUNG_CLAIMS):
        assert _claim_in_transaction(
            run, commit=True, lease_ttl=timedelta(seconds=I11_LEASE_SECONDS)
        ) == 1
    hung = {attempt["job_id"] for attempt in run.attempts()}
    assert len(hung) == I11_HUNG_CLAIMS
    _wait_until(
        lambda: len(
            query_rows(
                run.settings,
                "SELECT 1 AS expired FROM acquisition_job "
                "WHERE id = ANY(:ids) AND lease_expires_at < now()",
                {"ids": list(hung)},
            )
        )
        == I11_HUNG_CLAIMS,
        "el vencimiento de los leases",
    )
    charged_before = sum(row["claims_charged"] for row in _charge_rows(run).values())
    assert charged_before == I11_HUNG_CLAIMS

    config = SelectorConfig(
        fast_retry_seconds=0.0, settings_overrides={"heartbeat_interval_seconds": 0.3}
    )
    run.run_topology_until_drained(config)

    attempts = run.attempts()
    for job_id in hung:
        own = sorted((a for a in attempts if a["job_id"] == job_id), key=lambda a: a["attempt_no"])
        assert [a["attempt_no"] for a in own] == [1, 2], f"I11: intentos del job colgado {own}"
        assert own[0]["ended_at"] is not None, "el reaper no cerró el intento vencido"
    rows = assert_charge_equals_confirmed_claims(run)
    assert sum(row["claims_charged"] for row in rows) == run.seeded_job_count + I11_HUNG_CLAIMS
    run.assert_every_active_requester_has_scheduler_state()


# ---------------------------------------------------------------------------
# G-g2: `per_user_slot_share` en la pasada de envejecidos (X3) y `claim_scan_limit`
# ---------------------------------------------------------------------------

X3_AGED_USER_JOBS = 20
X3_FRESH_USER_JOBS = 10
X3_AGED_FOR = timedelta(hours=2)  # por encima de `max_queue_wait_s` (3600 s) de la configuración de caso
X3_AGED_JOB_SECONDS = 0.3
X3_FRESH_JOB_SECONDS = 0.01

SCAN_LIMIT_LOCKED_HEADS = 3
SCAN_LIMIT_DRAIN_USERS = 4
SCAN_LIMIT_DRAIN_JOBS_PER_USER = 12


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_x3_per_user_cap_also_holds_on_the_aged_pass(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """X3: el tope por usuario excluye también a las cabezas envejecidas (ADR-0028 §3).

    El usuario 0 tiene todos sus jobs envejecidos (`first_eligible_at` por encima de
    `max_queue_wait_s`) y el 1 jobs recientes con `V_u` muy alto. Las envejecidas van antes
    que cualquier `V_u`, así que sin el tope sobre ellas el usuario 0 ocuparía los 4 slots y
    el 1 esperaría. Se reconstruyen por intervalos los intentos en vuelo (como I4) y la
    afirmación es la misma: sólo se supera el tope si ningún otro usuario tenía cabeza bajo
    tope (relajación, ADR-0005 §5.10). Además se exige que el envejecido sea el primero en
    arrancar (la pasada de envejecidos se ejerció) y que el usuario 1 arranque antes de que
    el 0 agote su cola.
    """
    run = scheduler_repetition
    run.configure(max_parallel_jobs=4, per_user_slot_share=0.25, start_interval_ms=0)
    run.seed_job_counts([X3_AGED_USER_JOBS, X3_FRESH_USER_JOBS])
    run.set_virtual_time(1, 1000.0)
    run_sql(
        run.settings,
        [
            (
                "UPDATE acquisition_job SET first_eligible_at = now() - CAST(:aged_for AS interval) "
                "WHERE variant_key LIKE 'cc-0-%'",
                {"aged_for": X3_AGED_FOR},
            )
        ],
    )
    behaviours = {
        f"cc-0-{n}": VideoBehaviour(delay_seconds=X3_AGED_JOB_SECONDS)
        for n in range(X3_AGED_USER_JOBS)
    } | {
        f"cc-1-{n}": VideoBehaviour(delay_seconds=X3_FRESH_JOB_SECONDS)
        for n in range(X3_FRESH_USER_JOBS)
    }

    run.run_topology_until_drained(SelectorConfig(behaviours=behaviours))

    attempts = run.attempts()
    assert len(attempts) == run.seeded_job_count, "un intento por job"
    assert all(attempt["ended_at"] is not None for attempt in attempts)
    assert _user_of(attempts[0]) == "0", "las envejecidas deben ir primero (pasada de envejecidos)"
    for attempt in attempts:
        user = _user_of(attempt)
        in_flight = _in_flight_at(attempts, user, attempt["started_at"])
        if in_flight > PER_USER_CAP:
            assert not _other_user_has_head_under_the_cap(attempts, user, attempt["started_at"]), (
                f"X3: el usuario {user} tiene {in_flight} en vuelo con tope {PER_USER_CAP} "
                f"al arrancar {attempt['video_id']} y otro usuario tenía cabeza bajo tope. "
                f"Intentos (ms): {_timeline(attempts)}"
            )
    first_fresh_start = min(a["started_at"] for a in attempts if _user_of(a) == "1")
    aged_before_fresh = sum(
        1 for a in attempts if _user_of(a) == "0" and a["started_at"] < first_fresh_start
    )
    assert aged_before_fresh <= PER_USER_CAP, (
        f"X3: {aged_before_fresh} envejecidas arrancaron antes que la primera del usuario 1"
    )
    run.assert_every_active_requester_has_scheduler_state()


async def _claim_one_per_scan_limit(
    run: SchedulerRepetition, locked_usernames: list[str], scan_limits: list[int]
) -> list[list[uuid.UUID]]:
    """Con las solicitudes de `locked_usernames` bloqueadas `FOR UPDATE` por otra
    transacción, una reclamación (`p_max = 1`) por cada `claim_scan_limit` de la lista.
    Devuelve los `job_id` reclamados en cada una (vacía = fila centinela)."""
    owner = bounded_owner_engine(run.settings)
    worker = bounded_worker_engine(run.settings)
    try:
        async with owner.connect() as locker:
            await locker.execute(
                text(
                    "SELECT requester.id FROM job_requester AS requester "
                    "JOIN app_user ON app_user.id = requester.user_id "
                    "WHERE app_user.username = ANY(:names) FOR UPDATE OF requester"
                ),
                {"names": locked_usernames},
            )
            claimed_per_limit: list[list[uuid.UUID]] = []
            for scan_limit in scan_limits:
                async with owner.begin() as configuration:
                    await configuration.execute(
                        text("UPDATE acquisition_scheduler SET claim_scan_limit = :limit WHERE id = 1"),
                        {"limit": scan_limit},
                    )
                async with worker.connect() as claimer:
                    rows = (
                        await claimer.execute(
                            _CLAIM_SQL,
                            {"worker_id": "cc-scan-limit", "lease_ttl": timedelta(minutes=2)},
                        )
                    ).all()
                    await claimer.commit()
                claimed_per_limit.append([row.job_id for row in rows if row.job_id is not None])
            await locker.rollback()
            return claimed_per_limit
    finally:
        await owner.dispose()
        await worker.dispose()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_claim_scan_limit_stops_the_scan_after_that_many_skips(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """`claim_scan_limit` acota los saltos de una llamada (no el tamaño de la cola).

    Los 3 usuarios con menos `V_u` tienen sus solicitudes bloqueadas por otra transacción:
    cada intento de reclamar su cabeza falla con `lock_not_available` y cuenta como un
    salto. Con límite 3 la función se detiene tras los 3 saltos SIN llegar al usuario 3,
    que está libre, y devuelve la fila centinela; con límite 4 llega a él y lo reclama. Eso
    mide el escaneo en sí: una función que no respetase el límite habría reclamado ya al
    usuario 3 en la primera llamada.
    """
    run = scheduler_repetition
    users = SCAN_LIMIT_LOCKED_HEADS + 1
    run.configure(max_parallel_jobs=4, per_user_slot_share=1.0, start_interval_ms=0)
    run.seed_job_counts([2] * users)
    for user_index in range(users):
        run.set_virtual_time(user_index, float(user_index))

    claimed_with_limit, claimed_with_one_more = asyncio.run(
        _claim_one_per_scan_limit(
            run,
            [_username(index) for index in range(SCAN_LIMIT_LOCKED_HEADS)],
            [SCAN_LIMIT_LOCKED_HEADS, SCAN_LIMIT_LOCKED_HEADS + 1],
        )
    )

    assert claimed_with_limit == [], (
        f"con claim_scan_limit={SCAN_LIMIT_LOCKED_HEADS} y {SCAN_LIMIT_LOCKED_HEADS} cabezas "
        f"bloqueadas la función siguió escaneando y reclamó {claimed_with_limit}"
    )
    assert len(claimed_with_one_more) == 1, "con un salto más de margen debía reclamar al usuario libre"
    attempts = run.attempts()
    assert [_user_of(attempt) for attempt in attempts] == [str(SCAN_LIMIT_LOCKED_HEADS)]
    assert attempts[0]["job_id"] == claimed_with_one_more[0]
    charges = _charge_rows(run)
    assert {name: row["claims_charged"] for name, row in charges.items()} == {
        _username(index): int(index == SCAN_LIMIT_LOCKED_HEADS) for index in range(users)
    }
    run.assert_every_active_requester_has_scheduler_state()


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_a_queue_larger_than_a_scan_limit_of_one_is_still_drained_exactly_once(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """Con `claim_scan_limit = 1` y selectores compitiendo, la cola se vacía bien.

    Un único salto basta para que una llamada se rinda (los selectores compiten por las
    mismas cabezas), pero la siguiente llamada vuelve a empezar: ningún job se pierde ni se
    reclama dos veces, nadie queda sin servir, y el cobro coincide con las reclamaciones.
    """
    run = scheduler_repetition
    run.configure(
        max_parallel_jobs=4, per_user_slot_share=1.0, start_interval_ms=0, claim_scan_limit=1
    )
    run.seed_job_counts([SCAN_LIMIT_DRAIN_JOBS_PER_USER] * SCAN_LIMIT_DRAIN_USERS)

    run.run_topology_until_drained(
        SelectorConfig(
            behaviours={
                f"cc-{user}-{n}": VideoBehaviour(delay_seconds=0.02)
                for user in range(SCAN_LIMIT_DRAIN_USERS)
                for n in range(SCAN_LIMIT_DRAIN_JOBS_PER_USER)
            }
        )
    )

    _assert_one_attempt_per_job(run)
    served = {_user_of(attempt) for attempt in run.attempts()}
    assert served == {str(user) for user in range(SCAN_LIMIT_DRAIN_USERS)}
    rows = assert_charge_equals_confirmed_claims(run)
    assert sum(row["claims_charged"] for row in rows) == run.seeded_job_count
    run.assert_every_active_requester_has_scheduler_state()
