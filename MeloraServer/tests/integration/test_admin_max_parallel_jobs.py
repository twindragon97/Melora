"""`PUT /api/v1/admin/downloads/settings/max-parallel-jobs` y `MaxParallelJobs` contra `melora_ci` (M24c-3 I6).

Primera vez que el cambio real, la auditoria `downloads.settings.max_parallel_jobs.changed`, el `CHECK` 1..4 de la
0067 y el aviso en tiempo real se ejercitan contra Postgres. `acquisition_scheduler` es una fila unica compartida
con el resto de la bateria: cada prueba arranca con 2 y al terminar se deja el valor que habia antes.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from melora.acquisition.max_parallel_jobs import MaxParallelJobs, MaxParallelJobsDeniedError
from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.identity.permission_store import PermissionStore
from melora.platform.config import Settings
from tests.integration.test_account_events_stream_close import (  # noqa: F401  (fixtures por nombre)
    _http,
    _realtime_on,
    _running_app,
    _Stream,
    _streams,
)
from tests.integration.test_admin_queue_realtime import (
    _ARRIVAL_SECONDS,
    _LISTENING_SETTLE_SECONDS,
    _QUEUE_PATH,
    _event_within,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Env,
    _account,
    _fetch,
    client,
    env,
)
from tests.integration.test_migrations import _alembic_version
from tests.integration.test_scheduler_claim import _owner_run

_PATH = "/api/v1/admin/downloads/settings/max-parallel-jobs"
_ACTION = "downloads.settings.max_parallel_jobs.changed"
_START_VALUE = 2
_READ_SQL = text("SELECT max_parallel_jobs FROM acquisition_scheduler WHERE id = 1")
_WRITE_SQL = text("UPDATE acquisition_scheduler SET max_parallel_jobs = :value WHERE id = 1")
_PREVIOUS_TO_0067 = "0066_scheduler_notify"


@pytest.fixture(autouse=True)
async def _restore_scheduler(env: _Env) -> AsyncIterator[None]:
    async with env.owner_engine.begin() as connection:
        original = (await connection.execute(_READ_SQL)).scalar_one()
        await connection.execute(_WRITE_SQL, {"value": _START_VALUE})
    try:
        yield
    finally:
        async with env.owner_engine.begin() as connection:
            await connection.execute(_WRITE_SQL, {"value": original})


async def _current(env: _Env) -> int:
    return (await _fetch(env, "SELECT max_parallel_jobs FROM acquisition_scheduler WHERE id = 1", {}))[0][
        "max_parallel_jobs"
    ]


async def _audit(env: _Env) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT actor_user_id, change_summary FROM audit_event WHERE action = :action",
        {"action": _ACTION},
    )


async def test_a_real_change_updates_the_row_and_writes_one_audit_entry(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")

    response = await client.put(_PATH, json={"value": 3}, headers=admin.headers)

    assert response.status_code == 200, response.text
    assert response.json() == {"max_parallel_jobs": 3, "max_parallel_jobs_limit": 4}
    assert await _current(env) == 3
    rows = await _audit(env)
    assert len(rows) == 1
    assert rows[0]["actor_user_id"] == admin.user_id
    assert rows[0]["change_summary"] == {"from": 2, "to": 3}


async def test_the_same_value_is_200_without_audit(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")

    response = await client.put(_PATH, json={"value": _START_VALUE}, headers=admin.headers)

    assert response.status_code == 200, response.text
    assert response.json()["max_parallel_jobs"] == _START_VALUE
    assert await _current(env) == _START_VALUE
    assert await _audit(env) == []


async def test_out_of_range_is_422_and_the_row_is_untouched(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")

    response = await client.put(_PATH, json={"value": 5}, headers=admin.headers)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "downloads.max_parallel_jobs_out_of_range"
    assert await _current(env) == _START_VALUE
    assert await _audit(env) == []


async def test_the_database_check_rejects_5_for_the_app_role(env: _Env) -> None:
    async with env.app_engine.connect() as connection:
        with pytest.raises(DBAPIError) as refused:
            await connection.execute(text("UPDATE acquisition_scheduler SET max_parallel_jobs = 5"))
    assert "ck_acquisition_scheduler_max_parallel_jobs" in str(refused.value)
    assert "permission denied" not in str(refused.value)
    assert await _current(env) == _START_VALUE


async def test_a_listener_gets_403_and_the_row_is_untouched(env: _Env, client: httpx.AsyncClient) -> None:
    listener = await _account(env, "listener")

    response = await client.put(_PATH, json={"value": 3}, headers=listener.headers)

    assert response.status_code == 403, response.text
    assert await _current(env) == _START_VALUE
    assert await _audit(env) == []


async def test_the_service_rereads_the_actor_and_refuses_a_demoted_admin(env: _Env) -> None:
    admin = await _account(env, "admin")
    async with env.owner_engine.begin() as connection:
        await connection.execute(text("UPDATE app_user SET role = 'listener' WHERE id = :id"), {"id": admin.user_id})
    service = MaxParallelJobs(env.app_engine, PermissionStore(env.app_engine))

    with pytest.raises(MaxParallelJobsDeniedError):
        await service.change(value=3, actor_user_id=admin.user_id, actor_session_id=admin.session_id)

    assert await _current(env) == _START_VALUE
    assert await _audit(env) == []


async def test_another_admin_receives_the_realtime_event_with_the_new_value(env: _Env) -> None:
    actor = await _account(env, "admin")
    watcher = await _account(env, "owner")
    async with _running_app(env) as app, _http(app) as client:
        stream = _Stream(app, watcher, "watcher")
        async with _streams(stream):
            assert (await client.get(_QUEUE_PATH, headers=watcher.headers)).status_code == 200
            await asyncio.sleep(_LISTENING_SETTLE_SECONDS)

            response = await client.put(_PATH, json={"value": 3}, headers=actor.headers)

            assert response.status_code == 200, response.text
            data = await _event_within(stream, _ARRIVAL_SECONDS)
            assert data is not None, "no llego admin.downloads_queue.changed en 3 s"
            assert data["max_parallel_jobs"] == 3, data


async def test_0067_trims_a_seeded_7_to_4_and_applies_cleanly(test_db_env: Settings) -> None:
    await apply_migrations()
    original = (await _owner_run(test_db_env, "SELECT max_parallel_jobs FROM acquisition_scheduler WHERE id = 1"))[0][0]
    # Bajar a la 0066 borra `admin_paused_by`: la prueba exige la cola sin pausar para no perder un autor.
    paused = await _owner_run(test_db_env, "SELECT admin_paused_at FROM acquisition_scheduler WHERE id = 1")
    assert paused[0][0] is None, "la prueba de la 0067 necesita la cola sin pausar"
    try:
        await downgrade_to(_PREVIOUS_TO_0067)
        assert await _alembic_version(test_db_env) == _PREVIOUS_TO_0067
        # En la 0066 el CHECK es `>= 1`: el 7 entra.
        await _owner_run(test_db_env, "UPDATE acquisition_scheduler SET max_parallel_jobs = 7 WHERE id = 1")

        await apply_migrations()

        assert await _alembic_version(test_db_env) == code_head_revision()
        rows = await _owner_run(test_db_env, "SELECT max_parallel_jobs FROM acquisition_scheduler WHERE id = 1")
        assert rows[0][0] == 4
    finally:
        # Primero el valor (cabe en el CHECK de la 0066 y en el de la 0067) y después la subida: si la subida
        # fallara, la base no se quedaría además con el 7 sembrado.
        await _owner_run(
            test_db_env,
            "UPDATE acquisition_scheduler SET max_parallel_jobs = :value WHERE id = 1",
            {"value": original},
        )
        await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
