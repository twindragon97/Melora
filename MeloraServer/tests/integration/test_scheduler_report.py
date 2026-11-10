"""`public.melora_scheduler_report` y `public.melora_renew_lease` (M15 S2-IT2, migracion
0036) contra `melora_ci`.

Lo que solo se ve ejecutando (`docs/specifications/m15-queue.md` §5 S2-IT2, ADR-0028
§2.4, §4.1 y §4.2):

1. el informe es unico por intento y esta atado a worker, intento, lease y estado del
   job (`MLR02`, sin tocar el planificador);
2. I19: el slot viejo de un worker cuyo job se volvio a reclamar no gasta el informe
   del intento nuevo;
3. el freno: nivel base, absorcion, escalada con jobs distintos, job repetido, techo,
   recuperacion con limpias y olvido (D-236) que cuenta desde el fin del freno;
4. la racha de `unavailable` (solo solicitantes `active`/`paused`, un `not_found`
   anterior no cuenta, un `clean` la vacia);
5. el latido `melora_renew_lease`.

Los valores del freno se fijan en segundos en cada prueba y se restauran al terminar.
Los instantes se mueven escribiendo `brake_until`, `last_signal_at` y
`job_attempt.started_at` desde el propietario: dormir segundos haria la bateria lenta y
fragil. Los jobs que reclama la funcion de reclamacion son los de la prueba; la base no
debe tener otros jobs en cola mientras corre.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_scheduler_claim import (  # noqa: F401  (seed_world es una fixture)
    _WORKER_ID,
    _add_job,
    _claim,
    _owner_run,
    _set_scheduler,
    _World,
    seed_world,
)

_SETTINGS = {
    "max_parallel_jobs": 4,
    "per_user_slot_share": 1.0,
    "start_interval_ms": 0,
    "start_jitter": 0,
    "admin_priority_max_share": 0.5,
    "max_queue_wait_s": 3600,
    "claim_scan_limit": 16,
    "brake_base_s": 2,
    "brake_bot_base_s": 3,
    "brake_max_s": 8,
    "brake_clean_to_recover": 3,
    "brake_decay_s": 5,
    "unavailable_streak_to_brake": 3,
    "unavailable_streak_min_users": 2,
}
_RESET_STATE_SQL = (
    "UPDATE acquisition_scheduler SET next_start_not_before = NULL, brake_level = 0, "
    "brake_until = NULL, brake_reason = NULL, clean_since_brake = 0, last_signal_at = NULL, "
    "brake_signal_jobs = '{}', unavailable_streak_jobs = '{}', admin_paused_at = NULL, "
    "admin_paused_by = NULL WHERE id = 1"
)
_REPORT_SQL = "SELECT public.melora_scheduler_report(:w, :j, :n, :o)"
_STATE_SQL = (
    "SELECT brake_level, brake_reason, clean_since_brake, brake_signal_jobs, "
    "unavailable_streak_jobs, last_signal_at, brake_until, "
    "extract(epoch FROM brake_until - last_signal_at) AS brake_seconds "
    "FROM acquisition_scheduler WHERE id = 1"
)


@pytest.fixture(autouse=True)
async def _scheduler(test_db_env: Settings) -> AsyncIterator[None]:
    await apply_migrations()
    original = (
        await _owner_run(
            test_db_env,
            "SELECT " + ", ".join(_SETTINGS) + " FROM acquisition_scheduler WHERE id = 1",
        )
    )[0]
    await _owner_run(test_db_env, _RESET_STATE_SQL)
    await _set_scheduler(test_db_env, **_SETTINGS)
    try:
        yield
    finally:
        await _owner_run(test_db_env, _RESET_STATE_SQL)
        await _set_scheduler(test_db_env, **dict(zip(_SETTINGS, original, strict=True)))


# --- Ayudantes ------------------------------------------------------------------------


def _sqlstate(error: DBAPIError) -> str | None:
    original = error.orig
    return getattr(original, "sqlstate", None) or getattr(
        getattr(original, "__cause__", None), "sqlstate", None
    )


async def _worker_scalar(settings: Settings, statement: str, params: dict) -> object:
    engine = create_async_engine(settings.worker_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            return (await connection.execute(text(statement), params)).scalar()
    finally:
        await engine.dispose()


async def _report(
    settings: Settings, job_id: uuid.UUID, attempt_no: int, outcome: str, worker: str = _WORKER_ID
) -> str | None:
    value = await _worker_scalar(
        settings, _REPORT_SQL, {"w": worker, "j": job_id, "n": attempt_no, "o": outcome}
    )
    return None if value is None else str(value)


async def _report_error_code(
    settings: Settings, job_id: uuid.UUID, attempt_no: int, outcome: str, worker: str = _WORKER_ID
) -> str | None:
    with pytest.raises(DBAPIError) as raised:
        await _report(settings, job_id, attempt_no, outcome, worker)
    return _sqlstate(raised.value)


async def _state(settings: Settings) -> dict:
    state = dict((await _owner_run(settings, _STATE_SQL))[0]._mapping)
    if state["brake_seconds"] is not None:
        state["brake_seconds"] = float(state["brake_seconds"])
    return state


async def _start(
    settings: Settings, world: _World, requesters: dict[int, str] | None = None
) -> tuple[uuid.UUID, int]:
    """Un job nuevo reclamado por el worker de la prueba: (job, attempt_no)."""
    job_id = await _add_job(settings, world, requesters or {0: "active"})
    # En recuperacion la reclamacion alarga su ritmo: aqui solo importa tener el intento.
    await _owner_run(
        settings, "UPDATE acquisition_scheduler SET next_start_not_before = NULL WHERE id = 1"
    )
    rows = await _claim(settings, max_jobs=1)
    assert [row.job_id for row in rows] == [job_id]
    return job_id, rows[0].attempt_no


async def _end_brake(settings: Settings, seconds_ago: float = 1.0) -> None:
    await _owner_run(
        settings,
        "UPDATE acquisition_scheduler SET brake_until = now() - make_interval(secs => :s) "
        "WHERE id = 1",
        {"s": seconds_ago},
    )


async def _set_started(settings: Settings, job_id: uuid.UUID, attempt_no: int, seconds_ago: float) -> None:
    await _owner_run(
        settings,
        "UPDATE job_attempt SET started_at = now() - make_interval(secs => :s) "
        "WHERE job_id = :j AND attempt_no = :n AND ended_at IS NULL",
        {"s": seconds_ago, "j": job_id, "n": attempt_no},
    )


async def _attempt_outcome(settings: Settings, job_id: uuid.UUID, attempt_no: int) -> str | None:
    return (
        await _owner_run(
            settings,
            "SELECT scheduler_outcome FROM job_attempt WHERE job_id = :j AND attempt_no = :n",
            {"j": job_id, "n": attempt_no},
        )
    )[0][0]


async def _requeue_and_reclaim(settings: Settings, job_id: uuid.UUID) -> int:
    """Cierra el intento vigente, devuelve el job a la cola y lo reclama: el intento nuevo."""
    await _owner_run(
        settings,
        "UPDATE job_attempt SET ended_at = now() WHERE job_id = :j AND ended_at IS NULL",
        {"j": job_id},
    )
    await _owner_run(
        settings,
        "UPDATE acquisition_job SET state = 'queued', phase = NULL, locked_by = NULL WHERE id = :j",
        {"j": job_id},
    )
    rows = await _claim(settings, max_jobs=1)
    assert [row.job_id for row in rows] == [job_id]
    return rows[0].attempt_no


async def _queue_keeping_worker_and_lease(settings: Settings, job_id: uuid.UUID) -> None:
    """Job en `queued` con su worker y una lease vigente: aisla la comprobacion del estado
    (el disparador de `state` suelta la lease, que por si sola ya delataria el caso)."""
    await _owner_run(
        settings, "UPDATE acquisition_job SET state = 'queued', phase = NULL WHERE id = :j",
        {"j": job_id},
    )
    await _owner_run(
        settings,
        "UPDATE acquisition_job SET locked_by = :w, lease_expires_at = now() + interval '1 hour' "
        "WHERE id = :j",
        {"w": _WORKER_ID, "j": job_id},
    )


# --- 1. Informe unico y atado al intento -----------------------------------------------


async def test_un_segundo_informe_del_mismo_intento_da_mlr02_y_no_toca_el_planificador(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)
    assert await _report(test_db_env, job_id, attempt_no, "clean") is None
    before = await _state(test_db_env)

    assert await _report_error_code(test_db_env, job_id, attempt_no, "rate_limited") == "MLR02"

    assert await _state(test_db_env) == before
    assert before["brake_level"] == 0
    assert await _attempt_outcome(test_db_env, job_id, attempt_no) == "clean"


@pytest.mark.parametrize(
    "case", ["other_worker", "other_attempt", "lease_expired", "job_queued", "attempt_closed"]
)
async def test_un_informe_que_no_es_de_quien_informa_da_mlr02_y_no_toca_el_planificador(
    test_db_env: Settings, seed_world, case: str
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)
    worker, reported_attempt = _WORKER_ID, attempt_no
    if case == "other_worker":
        worker = "intruder-worker"
    elif case == "other_attempt":
        reported_attempt = attempt_no + 1
    elif case == "lease_expired":
        await _owner_run(
            test_db_env,
            "UPDATE acquisition_job SET lease_expires_at = now() - interval '1 second' "
            "WHERE id = :j",
            {"j": job_id},
        )
    elif case == "job_queued":
        await _queue_keeping_worker_and_lease(test_db_env, job_id)
    else:
        await _owner_run(
            test_db_env,
            "UPDATE job_attempt SET ended_at = now() WHERE job_id = :j AND ended_at IS NULL",
            {"j": job_id},
        )
    before = await _state(test_db_env)

    code = await _report_error_code(test_db_env, job_id, reported_attempt, "rate_limited", worker)

    assert code == "MLR02"
    assert await _state(test_db_env) == before
    assert before["brake_level"] == 0 and before["brake_signal_jobs"] == []
    assert await _attempt_outcome(test_db_env, job_id, attempt_no) is None


async def test_un_job_en_validating_si_puede_informar(test_db_env: Settings, seed_world) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)
    await _owner_run(
        test_db_env, "UPDATE acquisition_job SET state = 'validating' WHERE id = :j", {"j": job_id}
    )

    assert await _report(test_db_env, job_id, attempt_no, "rate_limited") == "brake_started"


async def test_un_resultado_desconocido_da_22023(test_db_env: Settings, seed_world) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)

    assert await _report_error_code(test_db_env, job_id, attempt_no, "exploded") == "22023"
    assert await _attempt_outcome(test_db_env, job_id, attempt_no) is None


# --- 2. I19 en SQL ---------------------------------------------------------------------


async def test_i19_el_slot_viejo_del_mismo_worker_no_gasta_el_informe_del_intento_nuevo(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, old_attempt = await _start(test_db_env, world)
    # La lease del slot viejo vence, el job se reclama y el mismo worker_id abre el
    # intento nuevo.
    new_attempt = await _requeue_and_reclaim(test_db_env, job_id)
    assert new_attempt == old_attempt + 1
    before = await _state(test_db_env)

    code = await _report_error_code(test_db_env, job_id, old_attempt, "rate_limited")

    assert code == "MLR02"
    assert await _attempt_outcome(test_db_env, job_id, new_attempt) is None
    assert await _state(test_db_env) == before
    # El informe del intento nuevo sigue disponible para su dueño.
    assert await _report(test_db_env, job_id, new_attempt, "rate_limited") == "brake_started"


# --- 3. Freno y olvido -----------------------------------------------------------------


async def test_rate_limited_frena_con_la_base_y_deja_el_nivel_1(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)

    assert await _report(test_db_env, job_id, attempt_no, "rate_limited") == "brake_started"

    state = await _state(test_db_env)
    assert (state["brake_level"], state["brake_reason"], state["clean_since_brake"]) == (
        1, "rate_limited", 0,
    )  # fmt: skip
    assert state["brake_seconds"] == pytest.approx(2.0, abs=0.001)
    assert state["brake_signal_jobs"] == [job_id]
    assert await _attempt_outcome(test_db_env, job_id, attempt_no) == "rate_limited"


async def test_bot_check_usa_su_propia_base(test_db_env: Settings, seed_world) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)

    assert await _report(test_db_env, job_id, attempt_no, "bot_check") == "bot_check"

    state = await _state(test_db_env)
    assert (state["brake_level"], state["brake_reason"]) == (1, "bot_check")
    assert state["brake_seconds"] == pytest.approx(3.0, abs=0.001)


@pytest.mark.parametrize("case", ["brake_active", "claimed_before_end_of_brake"])
async def test_una_senal_de_un_intento_reclamado_antes_del_fin_del_freno_se_absorbe(
    test_db_env: Settings, seed_world, case: str
) -> None:
    world = await seed_world([(0.0, True)])
    first, first_attempt = await _start(test_db_env, world)
    second, second_attempt = await _start(test_db_env, world)
    assert await _report(test_db_env, first, first_attempt, "rate_limited") == "brake_started"
    if case == "claimed_before_end_of_brake":
        # Freno ya terminado, pero el intento arranco antes de que terminase.
        await _end_brake(test_db_env, seconds_ago=1.0)
        await _set_started(test_db_env, second, second_attempt, seconds_ago=10.0)
    before = await _state(test_db_env)

    assert await _report(test_db_env, second, second_attempt, "rate_limited") is None

    after = await _state(test_db_env)
    assert after["brake_level"] == 1
    assert after["brake_signal_jobs"] == [first]
    assert after["brake_until"] == before["brake_until"]
    assert after["last_signal_at"] > before["last_signal_at"]
    assert await _attempt_outcome(test_db_env, second, second_attempt) == "rate_limited"


async def test_tras_el_freno_una_senal_de_otro_job_escala_de_nivel_hasta_el_techo(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)])
    jobs = [await _start(test_db_env, world) for _ in range(3)]
    observed: list[tuple[int, float]] = []

    for index, (job_id, attempt_no) in enumerate(jobs):
        if index > 0:
            await _end_brake(test_db_env)
            await _set_started(test_db_env, job_id, attempt_no, seconds_ago=0.0)
        assert await _report(test_db_env, job_id, attempt_no, "rate_limited") == "brake_started"
        state = await _state(test_db_env)
        observed.append((state["brake_level"], round(state["brake_seconds"], 3)))

    assert observed == [(1, 2.0), (2, 4.0), (3, 8.0)]
    assert (await _state(test_db_env))["brake_signal_jobs"] == [job for job, _ in jobs]


async def test_el_freno_nunca_pasa_de_brake_max_s(test_db_env: Settings, seed_world) -> None:
    await _set_scheduler(test_db_env, brake_max_s=5)
    world = await seed_world([(0.0, True)])
    jobs = [await _start(test_db_env, world) for _ in range(3)]

    for index, (job_id, attempt_no) in enumerate(jobs):
        if index > 0:
            await _end_brake(test_db_env)
            await _set_started(test_db_env, job_id, attempt_no, seconds_ago=0.0)
        await _report(test_db_env, job_id, attempt_no, "rate_limited")

    state = await _state(test_db_env)
    assert state["brake_level"] == 3  # 2 -> 4 -> min(8, 5)
    assert state["brake_seconds"] == pytest.approx(5.0, abs=0.001)


async def test_tras_el_freno_una_senal_del_mismo_job_frena_a_nivel_base_sin_escalar(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, first_attempt = await _start(test_db_env, world)
    assert await _report(test_db_env, job_id, first_attempt, "rate_limited") == "brake_started"
    await _end_brake(test_db_env)
    second_attempt = await _requeue_and_reclaim(test_db_env, job_id)

    assert await _report(test_db_env, job_id, second_attempt, "rate_limited") == "brake_started"

    state = await _state(test_db_env)
    assert state["brake_level"] == 1
    assert state["brake_seconds"] == pytest.approx(2.0, abs=0.001)
    assert state["brake_signal_jobs"] == [job_id]


async def test_con_limpias_en_recuperacion_el_nivel_vuelve_a_0(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)])
    # En recuperacion solo cabe un job en vuelo: se reclaman todos antes de poner el freno.
    early, early_attempt = await _start(test_db_env, world)
    later = [await _start(test_db_env, world) for _ in range(3)]
    await _set_started(test_db_env, early, early_attempt, seconds_ago=30.0)
    for job_id, attempt_no in later:
        await _set_started(test_db_env, job_id, attempt_no, seconds_ago=0.0)
    await _owner_run(
        test_db_env,
        "UPDATE acquisition_scheduler SET brake_level = 1, brake_reason = 'rate_limited', "
        "brake_until = now() - interval '1 second', last_signal_at = now() - interval '1 second', "
        "brake_signal_jobs = ARRAY[gen_random_uuid()] WHERE id = 1",
    )

    # Una limpia de un intento anterior al freno no cuenta para recuperar.
    assert await _report(test_db_env, early, early_attempt, "clean") is None
    assert (await _state(test_db_env))["clean_since_brake"] == 0

    counts: list[tuple[int, int]] = []
    for job_id, attempt_no in later:
        assert await _report(test_db_env, job_id, attempt_no, "clean") is None
        state = await _state(test_db_env)
        counts.append((state["brake_level"], state["clean_since_brake"]))

    assert counts == [(1, 1), (1, 2), (0, 3)]
    state = await _state(test_db_env)
    assert state["brake_reason"] is None and state["brake_signal_jobs"] == []


@pytest.mark.parametrize(
    ("case", "brake_until", "last_signal_at", "is_forgotten"),
    [
        ("decay_since_end_of_brake", "now() - interval '6 seconds'", "now() - interval '10 seconds'", True),
        ("end_of_brake_is_recent", "now() - interval '2 seconds'", "now() - interval '60 seconds'", False),
        ("last_signal_is_recent", "now() - interval '10 seconds'", "now() - interval '2 seconds'", False),
        ("brake_still_active", "now() + interval '60 seconds'", "now() - interval '600 seconds'", False),
    ],
)  # fmt: skip
async def test_el_olvido_cuenta_desde_el_fin_del_freno_y_nunca_con_el_freno_activo(
    test_db_env: Settings,
    seed_world,
    case: str,
    brake_until: str,
    last_signal_at: str,
    is_forgotten: bool,
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)
    # Los instantes son expresiones fijas de esta tabla (nunca entrada externa).
    await _owner_run(
        test_db_env,
        "UPDATE acquisition_scheduler SET brake_level = 2, brake_reason = 'rate_limited', "
        f"brake_until = {brake_until}, last_signal_at = {last_signal_at}, clean_since_brake = 1, "
        "brake_signal_jobs = ARRAY[gen_random_uuid(), gen_random_uuid()] WHERE id = 1",
    )

    # `neutral` no toca el freno: lo unico que cambia es el olvido.
    assert await _report(test_db_env, job_id, attempt_no, "neutral") is None

    state = await _state(test_db_env)
    if is_forgotten:
        assert (state["brake_level"], state["brake_reason"], state["clean_since_brake"]) == (
            0, None, 0,
        )  # fmt: skip
        assert state["brake_signal_jobs"] == []
    else:
        assert state["brake_level"] == 2, case
        assert state["brake_reason"] == "rate_limited"
        assert len(state["brake_signal_jobs"]) == 2


# --- 4. Racha de unavailable -----------------------------------------------------------


async def _streak_world(
    settings: Settings, seed_world, third_requester_state: str, *, earlier_not_found: bool = False
) -> tuple[_World, list[tuple[uuid.UUID, int]]]:
    """Tres jobs reclamados: los dos primeros solo de u0; el tercero, de u0 y de u1 (cuya
    solicitud pasa a `third_requester_state` despues de reclamar)."""
    world = await seed_world([(0.0, True), (0.0, True)])
    jobs = [await _start(settings, world), await _start(settings, world)]
    third = await _add_job(
        settings, world, {0: "active", 1: "active"}, previous_attempts=1 if earlier_not_found else 0
    )
    if earlier_not_found:
        await _owner_run(
            settings,
            "UPDATE job_attempt SET ended_at = now(), error_class = 'not_found' "
            "WHERE job_id = :j AND ended_at IS NULL",
            {"j": third},
        )
    rows = await _claim(settings, max_jobs=1)
    assert [row.job_id for row in rows] == [third]
    jobs.append((third, rows[0].attempt_no))
    await _owner_run(
        settings,
        "UPDATE job_requester SET state = :s WHERE job_id = :j AND user_id = :u",
        {"s": third_requester_state, "j": third, "u": world.user_ids[1]},
    )
    return world, jobs


async def test_tres_unavailable_de_un_solo_usuario_no_frenan(
    test_db_env: Settings, seed_world
) -> None:
    world = await seed_world([(0.0, True)])
    jobs = [await _start(test_db_env, world) for _ in range(3)]

    events = [await _report(test_db_env, job, attempt, "unavailable") for job, attempt in jobs]

    assert events == [None, None, "unavailable_streak_single_requester"]
    state = await _state(test_db_env)
    assert state["brake_level"] == 0 and state["brake_until"] is None
    assert len(state["unavailable_streak_jobs"]) == 2


@pytest.mark.parametrize(
    ("requester_state", "is_braking"),
    [("active", True), ("paused", True), ("cancelled", False)],
)
async def test_la_racha_con_dos_usuarios_frena_si_ambos_siguen_vivos(
    test_db_env: Settings, seed_world, requester_state: str, is_braking: bool
) -> None:
    _, jobs = await _streak_world(test_db_env, seed_world, requester_state)

    events = [await _report(test_db_env, job, attempt, "unavailable") for job, attempt in jobs]

    state = await _state(test_db_env)
    if is_braking:
        assert events == [None, None, "unavailable_streak_brake"]
        assert (state["brake_level"], state["brake_reason"]) == (1, "unavailable_streak")
        assert state["brake_seconds"] == pytest.approx(2.0, abs=0.001)
        assert state["unavailable_streak_jobs"] == []
        assert state["clean_since_brake"] == 0
    else:
        assert events == [None, None, "unavailable_streak_single_requester"]
        assert state["brake_level"] == 0 and state["brake_until"] is None


async def test_un_unavailable_de_un_job_con_un_intento_not_found_anterior_no_cuenta(
    test_db_env: Settings, seed_world
) -> None:
    _, jobs = await _streak_world(test_db_env, seed_world, "active", earlier_not_found=True)

    events = [await _report(test_db_env, job, attempt, "unavailable") for job, attempt in jobs]

    assert events == [None, None, None]
    state = await _state(test_db_env)
    assert state["brake_level"] == 0 and state["brake_until"] is None
    assert state["unavailable_streak_jobs"] == [jobs[0][0], jobs[1][0]]


async def test_un_clean_vacia_la_racha(test_db_env: Settings, seed_world) -> None:
    _, jobs = await _streak_world(test_db_env, seed_world, "active")
    world_clean = await _start_clean_job(test_db_env, jobs)
    assert await _report(test_db_env, jobs[0][0], jobs[0][1], "unavailable") is None
    assert await _report(test_db_env, jobs[1][0], jobs[1][1], "unavailable") is None
    assert len((await _state(test_db_env))["unavailable_streak_jobs"]) == 2

    assert await _report(test_db_env, *world_clean, "clean") is None

    assert (await _state(test_db_env))["unavailable_streak_jobs"] == []
    # Sin el clean este tercer unavailable (u0 + u1) habria frenado.
    assert await _report(test_db_env, jobs[2][0], jobs[2][1], "unavailable") is None
    state = await _state(test_db_env)
    assert state["brake_level"] == 0
    assert state["unavailable_streak_jobs"] == [jobs[2][0]]


async def _start_clean_job(settings: Settings, jobs: list[tuple[uuid.UUID, int]]) -> tuple[uuid.UUID, int]:
    """Un cuarto job reclamado, de u0, para informar `clean` en medio de la racha."""
    owner = (
        await _owner_run(
            settings,
            "SELECT user_id FROM job_requester WHERE job_id = :j AND state = 'active' LIMIT 1",
            {"j": jobs[0][0]},
        )
    )[0][0]
    track_id = (
        await _owner_run(
            settings, "SELECT track_id FROM acquisition_job WHERE id = :j", {"j": jobs[0][0]}
        )
    )[0][0]
    job_id = uuid.uuid4()
    await _owner_run(
        settings,
        "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
        "VALUES (:j, :t, :v, 'queued')",
        {"j": job_id, "t": track_id, "v": f"v-{job_id.hex[:12]}"},
    )
    await _owner_run(
        settings,
        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
        "VALUES (gen_random_uuid(), :j, :u, 'explicit_download', 'active')",
        {"j": job_id, "u": owner},
    )
    rows = await _claim(settings, max_jobs=1)
    assert [row.job_id for row in rows] == [job_id]
    return job_id, rows[0].attempt_no


# --- 5. melora_renew_lease -------------------------------------------------------------

_RENEW_SQL = "SELECT public.melora_renew_lease(:w, :j, :n, make_interval(secs => :ttl))"


async def _renew(
    settings: Settings, job_id: uuid.UUID, attempt_no: int, ttl_seconds: float, worker: str = _WORKER_ID
) -> object:
    return await _worker_scalar(
        settings, _RENEW_SQL, {"w": worker, "j": job_id, "n": attempt_no, "ttl": ttl_seconds}
    )


async def _lease(settings: Settings, job_id: uuid.UUID) -> dt.datetime | None:
    return (
        await _owner_run(
            settings, "SELECT lease_expires_at FROM acquisition_job WHERE id = :j", {"j": job_id}
        )
    )[0][0]


@pytest.mark.parametrize("state", ["downloading", "validating"])
async def test_el_latido_con_worker_intento_y_estado_correctos_renueva_la_lease(
    test_db_env: Settings, seed_world, state: str
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)
    await _owner_run(
        test_db_env,
        "UPDATE acquisition_job SET state = :s, lease_expires_at = now() + interval '10 seconds' "
        "WHERE id = :j",
        {"s": state, "j": job_id},
    )

    assert await _renew(test_db_env, job_id, attempt_no, 600) is True

    remaining = (await _lease(test_db_env, job_id)) - dt.datetime.now(dt.timezone.utc)
    assert dt.timedelta(seconds=595) < remaining <= dt.timedelta(seconds=600)


@pytest.mark.parametrize(
    "case", ["other_worker", "other_attempt", "attempt_closed", "job_queued", "unknown_job"]
)
async def test_el_latido_con_algo_mal_devuelve_false_y_no_escribe(
    test_db_env: Settings, seed_world, case: str
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)
    worker, renewed_attempt, renewed_job = _WORKER_ID, attempt_no, job_id
    if case == "other_worker":
        worker = "intruder-worker"
    elif case == "other_attempt":
        renewed_attempt = attempt_no + 1
    elif case == "attempt_closed":
        await _owner_run(
            test_db_env,
            "UPDATE job_attempt SET ended_at = now() WHERE job_id = :j AND ended_at IS NULL",
            {"j": job_id},
        )
    elif case == "job_queued":
        await _queue_keeping_worker_and_lease(test_db_env, job_id)
    else:
        renewed_job = uuid.uuid4()
    before = await _lease(test_db_env, job_id)

    assert await _renew(test_db_env, renewed_job, renewed_attempt, 600, worker) is False

    assert await _lease(test_db_env, job_id) == before


@pytest.mark.parametrize("ttl_seconds", [0.5, 3601.0])
async def test_un_ttl_fuera_de_1s_a_1h_da_22023(
    test_db_env: Settings, seed_world, ttl_seconds: float
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)
    before = await _lease(test_db_env, job_id)

    with pytest.raises(DBAPIError) as raised:
        await _renew(test_db_env, job_id, attempt_no, ttl_seconds)

    assert _sqlstate(raised.value) == "22023"
    assert await _lease(test_db_env, job_id) == before


@pytest.mark.parametrize("ttl_seconds", [1.0, 3600.0])
async def test_los_limites_del_ttl_son_validos(
    test_db_env: Settings, seed_world, ttl_seconds: float
) -> None:
    world = await seed_world([(0.0, True)])
    job_id, attempt_no = await _start(test_db_env, world)

    assert await _renew(test_db_env, job_id, attempt_no, ttl_seconds) is True
