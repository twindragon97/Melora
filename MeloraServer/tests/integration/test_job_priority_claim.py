"""La prioridad de un job (M24c-7 I9b, spec m24c §7.8) contra `melora_claim_jobs` en `melora_ci`.

1. I7: con la prioridad puesta por la ruta de la API, la reserva admin reclama ese job
   antes que la cabeza que elegiria la justicia por `V_u`; sin prioridad, gana la justicia.
2. `download_next_available` de la ficha de cuenta coincide con la reserva admin de la
   funcion de reclamacion (misma formula `cap`/`admin_limit`, incluido el olvido perezoso
   del freno).
"""

from __future__ import annotations

import datetime as dt
import uuid

import httpx
import pytest

from melora.platform.config import Settings
from tests.integration.test_admin_downloads_queue import _clean_queue  # noqa: F401  (autouse)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures)
    _account,
    _Env,
    client,
    env,
)
from tests.integration.test_scheduler_claim import (  # noqa: F401  (fixtures, algunas autouse)
    _scheduler,
    _add_job,
    _claim,
    _claimed_job_ids,
    _owner_run,
    _set_scheduler,
    seed_world,
)

_ACCOUNT_PATH = "/api/v1/admin/downloads/queue/accounts/{user_id}"


def _priority_path(job_id: object) -> str:
    return f"/api/v1/admin/downloads/jobs/{job_id}/priority"


async def _next_available(client: httpx.AsyncClient, admin) -> bool:
    response = await client.get(_ACCOUNT_PATH.format(user_id=admin.user_id), headers=admin.headers)
    assert response.status_code == 200, response.text
    return response.json()["download_next_available"]


async def test_prioridad_por_la_api_gana_a_la_justicia_y_sin_ella_gana_la_justicia(
    test_db_env: Settings, env: _Env, client: httpx.AsyncClient, seed_world
) -> None:
    admin = await _account(env, "owner")
    await _set_scheduler(test_db_env, max_parallel_jobs=2, admin_priority_max_share=0.5)
    # A tiene mas V_u que B: la justicia elegiria a B. C ocupa un hueco sin prioridad.
    world = await seed_world([(5.0, True), (0.0, True), (0.0, True)])
    await _add_job(test_db_env, world, {2: "active"}, state="downloading")
    job_a = await _add_job(test_db_env, world, {0: "active"})
    job_b = await _add_job(test_db_env, world, {1: "active"})

    control = await _claim(test_db_env)
    assert _claimed_job_ids(control) == [job_b]

    # Se devuelve el job de B a la cola y se pone la prioridad a A por la ruta.
    await _owner_run(
        test_db_env,
        "UPDATE acquisition_job SET state = 'queued', phase = NULL, locked_by = NULL, "
        "lease_expires_at = NULL WHERE id = :j",
        {"j": job_b},
    )
    put = await client.put(_priority_path(job_a), headers=admin.headers)
    assert put.status_code == 200, put.text

    prioritised = await _claim(test_db_env)

    assert _claimed_job_ids(prioritised) == [job_a]


_FAR_PAST = "now() - interval '30 days'"


@pytest.mark.parametrize(
    ("max_jobs", "share", "brake", "expected_flag"),
    [
        (1, 0.5, None, False),
        (1, 1.0, None, False),  # floor(1 * 1.0) = 1, pero el tope `cap - 1` lo deja en 0
        (2, 0.5, None, True),
        (4, 0.5, None, True),
        (2, 0.0, None, False),
        (4, 0.5, "in_force", False),
        (2, 0.5, "forgettable", True),
        (4, 0.5, "recovering", False),  # cap = 1 -> reserva admin 0, aunque max_jobs sea 4
    ],
    ids=[
        "max1",
        "max1_share1",
        "max2",
        "max4",
        "share0",
        "brake_in_force",
        "brake_forgettable",
        "brake_recovering",
    ],
)
async def test_download_next_available_coincide_con_la_reserva_de_la_reclamacion(
    test_db_env: Settings,
    env: _Env,
    client: httpx.AsyncClient,
    seed_world,
    max_jobs: int,
    share: float,
    brake: str | None,
    expected_flag: bool,
) -> None:
    admin = await _account(env, "owner")
    await _set_scheduler(
        test_db_env, max_parallel_jobs=max_jobs, admin_priority_max_share=share, per_user_slot_share=1.0
    )
    if brake == "in_force":
        await _owner_run(
            test_db_env,
            "UPDATE acquisition_scheduler SET brake_level = 1, brake_reason = 'rate_limited', "
            "last_signal_at = now(), brake_until = now() + interval '1 hour' WHERE id = 1",
        )
    elif brake == "forgettable":
        await _owner_run(
            test_db_env,
            f"UPDATE acquisition_scheduler SET brake_level = 1, brake_reason = 'rate_limited', "  # noqa: S608
            f"last_signal_at = {_FAR_PAST}, brake_until = {_FAR_PAST} WHERE id = 1",
        )
    elif brake == "recovering":
        # Freno ya vencido pero dentro de `brake_decay_s`: no se olvida, la reclamacion usa cap = 1.
        await _owner_run(
            test_db_env,
            "UPDATE acquisition_scheduler SET brake_level = 1, brake_reason = 'rate_limited', "
            "brake_decay_s = 3600, last_signal_at = now() - interval '1 second', "
            "brake_until = now() - interval '1 second' WHERE id = 1",
        )
    world = await seed_world([(5.0, True), (0.0, True)])
    job_a = await _add_job(test_db_env, world, {0: "active"}, admin_priority=1)
    job_b = await _add_job(test_db_env, world, {1: "active"})

    flag = await _next_available(client, admin)

    assert flag is expected_flag
    if brake == "in_force":
        # Con el freno vigente la funcion no reclama nada: ni la reserva ni la justicia.
        assert _claimed_job_ids(await _claim(test_db_env)) == []
    else:
        expected_job = job_a if expected_flag else job_b
        assert _claimed_job_ids(await _claim(test_db_env)) == [expected_job]
