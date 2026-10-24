"""`queue_wait` de las filas de Downloads (M15 S8b, ADR-0028 §6 U10)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from melora.acquisition.models import JobState, RequesterState
from melora.acquisition.store import InstanceWaitState, read_instance_wait_state
from melora.interfaces.http.download_rows import DownloadRow, QueueWait, merge_download_rows
from melora.interfaces.http.routes.downloads import _download_list_row_body
from tests.unit.test_download_queue_position import _deferred, _job

_FREE = InstanceWaitState()
_ADMIN = InstanceWaitState(is_admin_paused=True)
_BRAKE = InstanceWaitState(is_brake_active=True)
_RECOVERY = InstanceWaitState(is_recovering=True)
_LIMIT = InstanceWaitState(own_in_flight=1, per_user_cap=1)


def _wait(state: InstanceWaitState, *, jobs=(), items=()) -> list[QueueWait | None]:
    rows = merge_download_rows(
        live_jobs=list(jobs), batch_items=list(items), open_picks=[], failed_jobs=[],
        wait_state=state,
    )
    return [row.queue_wait for row in rows]


def _one(state: InstanceWaitState, **kwargs) -> QueueWait | None:
    (value,) = _wait(state, **kwargs)
    return value


def _paused_job():
    return _job(requester_state=RequesterState.PAUSED, state=JobState.QUEUED)


# --- 1. Un escalón cada uno ---------------------------------------------------


def test_paused_by_you() -> None:
    assert _one(_FREE, jobs=[_paused_job()]) is QueueWait.PAUSED_BY_YOU


def test_paused_by_you_tambien_con_el_job_en_curso() -> None:
    job = _job(requester_state=RequesterState.PAUSED, state=JobState.DOWNLOADING)
    assert _one(_FREE, jobs=[job]) is QueueWait.PAUSED_BY_YOU


def test_paused_by_admin() -> None:
    assert _one(_ADMIN, jobs=[_job()]) is QueueWait.PAUSED_BY_ADMIN


def test_slowed_down_con_el_freno_activo() -> None:
    assert _one(_BRAKE, jobs=[_job()]) is QueueWait.SLOWED_DOWN


def test_one_at_a_time_en_recuperacion() -> None:
    assert _one(_RECOVERY, jobs=[_job()]) is QueueWait.ONE_AT_A_TIME


def test_your_limit() -> None:
    assert _one(_LIMIT, jobs=[_job()]) is QueueWait.YOUR_LIMIT


def test_waiting_turn_es_el_resto() -> None:
    assert _one(_FREE, jobs=[_job()]) is QueueWait.WAITING_TURN


def test_deferred() -> None:
    assert _one(_FREE, items=[_deferred()]) is QueueWait.DEFERRED


def test_por_debajo_del_tope_propio_no_es_your_limit() -> None:
    assert _one(InstanceWaitState(own_in_flight=1, per_user_cap=2), jobs=[_job()]) is (
        QueueWait.WAITING_TURN
    )


# --- 2. El escalón superior gana ---------------------------------------------


def test_cada_escalon_gana_al_siguiente() -> None:
    everything = InstanceWaitState(
        is_admin_paused=True, is_brake_active=True, is_recovering=True,
        own_in_flight=1, per_user_cap=1,
    )
    assert _one(everything, jobs=[_job()]) is QueueWait.PAUSED_BY_ADMIN
    assert _one(everything, jobs=[_paused_job()]) is QueueWait.PAUSED_BY_YOU
    no_admin = InstanceWaitState(
        is_brake_active=True, is_recovering=True, own_in_flight=1, per_user_cap=1
    )
    assert _one(no_admin, jobs=[_job()]) is QueueWait.SLOWED_DOWN
    no_brake = InstanceWaitState(is_recovering=True, own_in_flight=1, per_user_cap=1)
    assert _one(no_brake, jobs=[_job()]) is QueueWait.ONE_AT_A_TIME
    assert _one(_LIMIT, jobs=[_job()]) is QueueWait.YOUR_LIMIT


def test_diferido_de_un_usuario_en_pausa_dice_paused_by_you() -> None:
    assert _one(_ADMIN, items=[_deferred(owner_paused=True)]) is QueueWait.PAUSED_BY_YOU


def test_diferido_sin_pausa_propia_dice_deferred_aunque_la_instancia_este_pausada() -> None:
    assert _one(_ADMIN, items=[_deferred()]) is QueueWait.DEFERRED


# --- 3. null fuera de las filas en cola --------------------------------------


@pytest.mark.parametrize(
    "state", [JobState.DOWNLOADING, JobState.VALIDATING, JobState.REQUESTED]
)
def test_filas_que_no_estan_en_cola_llevan_null(state: JobState) -> None:
    assert _one(_ADMIN, jobs=[_job(state=state)]) is None


def test_el_cuerpo_serializa_la_cadena_o_null() -> None:
    queued, running = merge_download_rows(
        live_jobs=[_job(), _job(state=JobState.DOWNLOADING)], batch_items=[],
        open_picks=[], failed_jobs=[], wait_state=_BRAKE,
    )
    assert _download_list_row_body(queued, {})["queue_wait"] == "slowed_down"
    assert _download_list_row_body(running, {})["queue_wait"] is None


def test_sin_lectura_de_instancia_la_fila_en_cola_espera_turno() -> None:
    (row,) = merge_download_rows(
        live_jobs=[_job()], batch_items=[], open_picks=[], failed_jobs=[]
    )
    assert isinstance(row, DownloadRow)
    assert row.queue_wait is QueueWait.WAITING_TURN


# --- 4. Una sola lectura de instancia ----------------------------------------


class _CountingConnection:
    def __init__(self) -> None:
        self.executions = 0

    async def execute(self, statement, parameters=None):
        self.executions += 1
        row = SimpleNamespace(
            is_admin_paused=False, is_brake_active=True, is_recovering=False,
            per_user_cap=1, own_in_flight=3,
        )
        return SimpleNamespace(one_or_none=lambda: row)


async def test_la_lectura_de_instancia_es_una_sola_consulta() -> None:
    connection = _CountingConnection()
    state = await read_instance_wait_state(connection, user_id=uuid.uuid4())  # type: ignore[arg-type]
    assert connection.executions == 1
    assert state == InstanceWaitState(
        is_admin_paused=False, is_brake_active=True, is_recovering=False,
        own_in_flight=3, per_user_cap=1,
    )


def test_fusionar_muchas_filas_no_vuelve_a_leer_la_instancia() -> None:
    # `merge_download_rows` es pura: recibe el estado ya leído, así que N filas
    # no pueden costar N lecturas.
    rows = merge_download_rows(
        live_jobs=[_job() for _ in range(20)], batch_items=[], open_picks=[],
        failed_jobs=[], wait_state=_LIMIT,
    )
    assert {row.queue_wait for row in rows} == {QueueWait.YOUR_LIMIT}
