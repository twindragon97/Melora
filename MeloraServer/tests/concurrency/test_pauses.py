"""Scheduler Concurrency Gate, pieza G-c2a: I18 parte 1 (la matriz de pausas), topologías B y A.

Las tres pausas son independientes (ADR-0028 §1, §2.5):

- **propia:** `user_scheduler_state.paused_at` más `job_requester.state = 'paused'`, escrita por
  `OwnPauseService` (servicio real, motor del rol de la aplicación);
- **freno de instancia:** `acquisition_scheduler.brake_until`/`brake_level`;
- **pausa admin:** `acquisition_scheduler.admin_paused_at`.

Cada caso siembra dos usuarios con un job `queued` cada uno: A (el que puede pausarse) y B (el
testigo, que sólo depende del freno y de la pausa admin). Lo que se afirma es **qué jobs tienen
algún intento** con selectores reales corriendo, nunca un estado intermedio: un job reclamado
acaba bien en milisegundos (proveedor falso), así que «reclamado» es «tiene `job_attempt`».
Para afirmar que algo **no** se reclama se deja pasar `QUIET_SECONDS` con los selectores vivos.

G-c2b añadirá aquí la pausa concurrente (cero `40P01`); `_pause`/`_resume` y `Api` están
pensados para reutilizarse.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.acquisition.models import RequesterOrigin
from melora.acquisition.own_pause import OwnPauseService
from melora.acquisition.service import AcquisitionService
from melora.acquisition.settings import AcquisitionSettings
from melora.platform.config import Settings
from tests.concurrency.conftest import (
    PYTEST_LOCK_TIMEOUT_MS,
    PYTEST_STATEMENT_TIMEOUT_MS,
    REPETITIONS,
    USER_PREFIX,
    SchedulerRepetition,
    query_rows,
    run_sql,
)

pytestmark = pytest.mark.concurrency

STEP_TIMEOUT_SECONDS = 40.0
#: Con los selectores vivos, lo que no se reclama en este tiempo es que no se reclama. El sondeo
#: de los selectores del arnés es de decenas de milisegundos, así que son decenas de sondeos.
QUIET_SECONDS = 0.8
ADMIN_PAUSE_SQL = "UPDATE acquisition_scheduler SET admin_paused_at = now() WHERE id = 1"
ADMIN_RESUME_SQL = "UPDATE acquisition_scheduler SET admin_paused_at = NULL WHERE id = 1"
#: Freno en curso, con nivel 1 (recuperación: tope 1 tras terminar).
BRAKE_ON_SQL = (
    "UPDATE acquisition_scheduler SET brake_level = 1, brake_until = now() + interval '1 hour', "
    "brake_reason = 'rate_limited', last_signal_at = now() WHERE id = 1"
)
#: «Fin del freno»: `brake_until` en el pasado, el nivel se queda (el olvido tarda `brake_decay_s`).
BRAKE_ENDED_SQL = (
    "UPDATE acquisition_scheduler SET brake_until = now() - interval '1 second' WHERE id = 1"
)
VIDEO_A, VIDEO_B = "cc-a-0", "cc-b-0"


# ---------------------------------------------------------------------------
# La API, desde el proceso de pytest
# ---------------------------------------------------------------------------


def _app_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.app_database_url,
        poolclass=NullPool,
        connect_args={
            "server_settings": {
                "lock_timeout": str(PYTEST_LOCK_TIMEOUT_MS),
                "statement_timeout": str(PYTEST_STATEMENT_TIMEOUT_MS),
            }
        },
    )


def _user_id(run: SchedulerRepetition, user_index: int) -> uuid.UUID:
    return query_rows(
        run.settings,
        "SELECT id FROM app_user WHERE username = :username",
        {"username": f"{USER_PREFIX}user-{user_index}"},
    )[0]["id"]


def _pause(run: SchedulerRepetition, user_index: int) -> None:
    _change_pause(run, user_index, paused=True)


def _resume(run: SchedulerRepetition, user_index: int) -> None:
    _change_pause(run, user_index, paused=False)


def _change_pause(run: SchedulerRepetition, user_index: int, *, paused: bool) -> None:
    user_id = _user_id(run, user_index)

    async def change() -> None:
        engine = _app_engine(run.settings)
        try:
            service = OwnPauseService(engine=engine)
            result = await (service.pause if paused else service.resume)(user_id=user_id)
            assert result.wrote, "la pausa propia debía escribir"
        finally:
            await engine.dispose()

    asyncio.run(change())


def _request_new_track(run: SchedulerRepetition, user_index: int, track_id: uuid.UUID) -> None:
    """Una petición nueva por `AcquisitionService.ensure_playable` (D-234)."""
    user_id = _user_id(run, user_index)

    async def request() -> None:
        engine = _app_engine(run.settings)
        try:
            service = AcquisitionService(engine=engine, settings=AcquisitionSettings())
            await service.ensure_playable(
                track_id=track_id,
                variant_key=VIDEO_NEW,
                user_id=user_id,
                origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
            )
        finally:
            await engine.dispose()

    asyncio.run(request())


# ---------------------------------------------------------------------------
# Siembra y observación
# ---------------------------------------------------------------------------


def _seed_pair(run: SchedulerRepetition) -> None:
    """Usuario 0 (A) con `cc-a-0` y usuario 1 (B) con `cc-b-0`, ambos `queued` y activos."""
    run.seed_videos([VIDEO_A, VIDEO_B], users=2)


def _claimed_videos(run: SchedulerRepetition) -> set[str]:
    return {attempt["video_id"] for attempt in run.attempts()}


def _expect_claimed(
    run: SchedulerRepetition, handles: list, expected: set[str], description: str
) -> None:
    """Espera a que se hayan reclamado `expected`, deja pasar `QUIET_SECONDS` y afirma que lo
    reclamado es **exactamente** `expected` (ni uno más)."""
    if expected:
        run.wait_until(
            f"{description}: reclamados {sorted(expected)}",
            lambda: expected <= _claimed_videos(run),
            handles,
            STEP_TIMEOUT_SECONDS,
        )
    time.sleep(QUIET_SECONDS)
    assert _claimed_videos(run) == expected, (
        f"I18 ({description}): se esperaba reclamado {sorted(expected)} y lo está "
        f"{sorted(_claimed_videos(run))}"
    )


def _states(run: SchedulerRepetition) -> dict[str, dict]:
    rows = query_rows(
        run.settings,
        "SELECT job.variant_key AS video_id, job.state AS job_state, requester.state AS "
        "requester_state FROM acquisition_job AS job JOIN job_requester AS requester "
        "ON requester.job_id = job.id",
    )
    return {row["video_id"]: row for row in rows}


# ---------------------------------------------------------------------------
# La matriz 2x2x2 (propia, freno, admin)
# ---------------------------------------------------------------------------

MATRIX = [
    pytest.param(own, brake, admin, id=f"own={own}-brake={brake}-admin={admin}")
    for own in (False, True)
    for brake in (False, True)
    for admin in (False, True)
]


def _setup_matrix_case(run: SchedulerRepetition, *, own: bool, brake: bool, admin: bool) -> None:
    run.configure_brake()
    _seed_pair(run)
    if own:
        _pause(run, 0)
    statements = []
    if brake:
        statements.append((BRAKE_ON_SQL, None))
    if admin:
        statements.append((ADMIN_PAUSE_SQL, None))
    if statements:
        run_sql(run.settings, statements)


@pytest.mark.parametrize("repetition", range(REPETITIONS))
@pytest.mark.parametrize("own, brake, admin", MATRIX)
def test_i18_matrix_end_of_brake_and_admin_resume_do_not_reactivate_a_paused_user(
    scheduler_repetition: SchedulerRepetition,
    repetition: int,
    own: bool,
    brake: bool,
    admin: bool,
) -> None:
    """I18: cada pausa sólo levanta lo suyo.

    B (el testigo) se reclama sólo sin freno vigente y sin pausa admin. A además necesita no estar
    pausado por sí mismo. El fin del freno y levantar la pausa admin dejan a A donde estaba: A
    sólo se reclama cuando él mismo reanuda.
    """
    run = scheduler_repetition
    _setup_matrix_case(run, own=own, brake=brake, admin=admin)
    claimed: set[str] = set()
    handles, stop_event = run.start_topology()
    try:
        if not brake and not admin:
            claimed.add(VIDEO_B)
            if not own:
                claimed.add(VIDEO_A)
        _expect_claimed(run, handles, claimed, "estado inicial")
        if own:
            states = _states(run)
            assert states[VIDEO_A]["requester_state"] == "paused"
            assert states[VIDEO_A]["job_state"] == "queued"

        if brake:
            run_sql(run.settings, [(BRAKE_ENDED_SQL, None)])
            if not admin:
                claimed.add(VIDEO_B)
                if not own:
                    claimed.add(VIDEO_A)
            _expect_claimed(run, handles, claimed, "fin del freno")

        if admin:
            run_sql(run.settings, [(ADMIN_RESUME_SQL, None)])
            claimed.add(VIDEO_B)
            if not own:
                claimed.add(VIDEO_A)
            _expect_claimed(run, handles, claimed, "pausa admin levantada")

        if own:
            _resume(run, 0)
            claimed.add(VIDEO_A)
            _expect_claimed(run, handles, claimed, "A reanuda")
            assert _states(run)[VIDEO_A]["requester_state"] == "active"
    finally:
        run.stop_selectors(handles, stop_event)
    run.assert_every_active_requester_has_scheduler_state()


RESUME_DOES_NOT_LIFT = [
    pytest.param(brake, admin, id=f"brake={brake}-admin={admin}")
    for brake, admin in ((True, False), (False, True), (True, True))
]


@pytest.mark.parametrize("repetition", range(REPETITIONS))
@pytest.mark.parametrize("brake, admin", RESUME_DOES_NOT_LIFT)
def test_i18_resume_all_lifts_neither_the_brake_nor_the_admin_pause(
    scheduler_repetition: SchedulerRepetition,
    repetition: int,
    brake: bool,
    admin: bool,
) -> None:
    """I18: «Resume all» de A (pausado) con freno vigente y/o pausa admin no reclama nada, ni de
    A ni del testigo B, ni toca `brake_until` ni `admin_paused_at`; al levantar lo de la
    instancia, se reclaman los dos."""
    run = scheduler_repetition
    _setup_matrix_case(run, own=True, brake=brake, admin=admin)
    before = _instance_pauses(run)
    handles, stop_event = run.start_topology()
    try:
        _expect_claimed(run, handles, set(), "estado inicial")
        _resume(run, 0)
        _expect_claimed(run, handles, set(), "A reanuda con la instancia parada")
        assert _instance_pauses(run) == before, "I18: reanudar tocó el freno o la pausa admin"
        assert _states(run)[VIDEO_A]["requester_state"] == "active"

        statements = []
        if brake:
            statements.append((BRAKE_ENDED_SQL, None))
        if admin:
            statements.append((ADMIN_RESUME_SQL, None))
        run_sql(run.settings, statements)
        _expect_claimed(run, handles, {VIDEO_A, VIDEO_B}, "instancia libre")
    finally:
        run.stop_selectors(handles, stop_event)
    run.assert_every_active_requester_has_scheduler_state()


def _instance_pauses(run: SchedulerRepetition) -> dict:
    return query_rows(
        run.settings,
        "SELECT brake_until, brake_level, admin_paused_at FROM acquisition_scheduler WHERE id = 1",
    )[0]


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i18_a_paused_users_job_that_fails_back_to_queued_is_not_claimed(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """I18: el job de A, pausado, que «falló y volvió a `queued`» (fijado con SQL del propietario:
    un intento previo y `next_attempt_at` ya vencido, o sea reclamable salvo por la pausa) no se
    reclama; el testigo B sí. Al reanudar A, se reclama."""
    run = scheduler_repetition
    run.configure_brake()
    _seed_pair(run)
    run_sql(
        run.settings,
        [
            (
                "UPDATE acquisition_job SET state = 'queued', attempts = 1, "
                "next_attempt_at = now() - interval '1 minute' WHERE variant_key = :video",
                {"video": VIDEO_A},
            )
        ],
    )
    _pause(run, 0)
    handles, stop_event = run.start_topology()
    try:
        _expect_claimed(run, handles, {VIDEO_B}, "A pausado con su job reencolado")
        _resume(run, 0)
        _expect_claimed(run, handles, {VIDEO_A, VIDEO_B}, "A reanuda")
    finally:
        run.stop_selectors(handles, stop_event)


# ---------------------------------------------------------------------------
# R-L1
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i18_rl1_a_job_whose_only_active_requester_pauses_is_not_claimed(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """R-L1: un job con una única solicitud, pausada, no se reclama ni se cobra a nadie."""
    run = scheduler_repetition
    run.configure_brake()
    run.seed_videos([VIDEO_A], users=1)
    _pause(run, 0)
    handles, stop_event = run.start_topology()
    try:
        _expect_claimed(run, handles, set(), "único solicitante pausado")
        charged = _charges(run)
        assert charged == {0: (0.0, 0)}, f"R-L1: se cobró a un usuario pausado: {charged}"
    finally:
        run.stop_selectors(handles, stop_event)


def _charges(run: SchedulerRepetition) -> dict[int, tuple[float, int]]:
    rows = query_rows(
        run.settings,
        "SELECT app_user.username, state_row.virtual_time, state_row.claims_charged "
        "FROM user_scheduler_state AS state_row JOIN app_user ON app_user.id = state_row.user_id "
        f"WHERE app_user.username LIKE '{USER_PREFIX}user-%'",
    )
    return {
        int(row["username"].rsplit("-", 1)[1]): (row["virtual_time"], row["claims_charged"])
        for row in rows
    }


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i18_rl1_a_job_shared_by_a_paused_and_an_active_requester_is_claimed_and_charges_only_the_active_one(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """R-L1: el job `cc-a-0` lo piden A (pausado) y C (activo). Se reclama y el cobro
    (`virtual_time` y `claims_charged`) es sólo para C; A queda con sus valores de partida."""
    run = scheduler_repetition
    run.configure_brake()
    run.seed_videos([VIDEO_A], users=2)
    run_sql(
        run.settings,
        [
            (
                "INSERT INTO job_requester (id, job_id, user_id, origin, state, requested_at) "
                "SELECT gen_random_uuid(), job.id, :user_id, 'explicit_download', 'active', now() "
                "FROM acquisition_job AS job WHERE job.variant_key = :video",
                {"user_id": _user_id(run, 1), "video": VIDEO_A},
            )
        ],
    )
    _pause(run, 0)
    assert _requester_states(run) == {0: "paused", 1: "active"}
    handles, stop_event = run.start_topology()
    try:
        _expect_claimed(run, handles, {VIDEO_A}, "job compartido con un solicitante activo")
    finally:
        run.stop_selectors(handles, stop_event)
    charged = _charges(run)
    assert charged[0] == (0.0, 0), f"R-L1: se cobró al solicitante pausado: {charged[0]}"
    assert charged[1] == (1.0, 1), f"R-L1: el solicitante activo debía pagar una vez: {charged[1]}"
    assert _requester_states(run) == {0: "paused", 1: "active"}


def _requester_states(run: SchedulerRepetition) -> dict[int, str]:
    rows = query_rows(
        run.settings,
        "SELECT app_user.username, requester.state FROM job_requester AS requester "
        "JOIN app_user ON app_user.id = requester.user_id",
    )
    return {int(row["username"].rsplit("-", 1)[1]): row["state"] for row in rows}


VIDEO_NEW = "cc-new-0"


@pytest.mark.parametrize("repetition", range(REPETITIONS))
def test_i18_d234_a_new_request_during_the_pause_is_born_active_and_is_claimed(
    scheduler_repetition: SchedulerRepetition, repetition: int
) -> None:
    """D-234: con A pausado, una petición nueva (`ensure_playable` real) nace `active` y se
    reclama; la solicitud anterior, pausada, sigue sin reclamarse."""
    run = scheduler_repetition
    run.configure_brake()
    run.seed_videos([VIDEO_A, VIDEO_NEW], users=1)
    new_track_id = query_rows(
        run.settings, "SELECT id FROM track WHERE variant_key = :video", {"video": VIDEO_NEW}
    )[0]["id"]
    run_sql(
        run.settings,
        [
            (
                "DELETE FROM job_requester WHERE job_id IN "
                "(SELECT id FROM acquisition_job WHERE variant_key = :video)",
                {"video": VIDEO_NEW},
            ),
            ("DELETE FROM acquisition_job WHERE variant_key = :video", {"video": VIDEO_NEW}),
        ],
    )
    _pause(run, 0)
    handles, stop_event = run.start_topology()
    try:
        _expect_claimed(run, handles, set(), "A pausado, sin petición nueva")
        _request_new_track(run, 0, new_track_id)
        _expect_claimed(run, handles, {VIDEO_NEW}, "petición nueva durante la pausa")
        assert _requester_states_by_video(run) == {VIDEO_A: "paused", VIDEO_NEW: "active"}
    finally:
        run.stop_selectors(handles, stop_event)
    run.assert_every_active_requester_has_scheduler_state()


def _requester_states_by_video(run: SchedulerRepetition) -> dict[str, str]:
    rows = query_rows(
        run.settings,
        "SELECT job.variant_key AS video_id, requester.state FROM job_requester AS requester "
        "JOIN acquisition_job AS job ON job.id = requester.job_id",
    )
    return {row["video_id"]: row["state"] for row in rows}
