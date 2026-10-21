"""Disparadores de `acquisition_job` sobre el contador de version (M19 S1b-IT, parte A).

`test_migrations.py::test_0034_...` cubre catalogo, permisos y downgrade, y un caso
basico. Aqui se prueba el comportamiento con avisos `LISTEN` y varios solicitantes:

- un `UPDATE` de estado confirmado como `melora_worker` (sin privilegios sobre
  `job_requester` ni el contador) sube al solicitante `active` y avisa;
- un job compartido sube a todos los `active` en 1 y no toca a un `cancelled`;
- el latido del lease y las columnas de progreso no suben ni avisan.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.integration.test_download_version_counter import (
    _DELIVERY_TIMEOUT_SECONDS,
    _SILENCE_SECONDS,
    _drain_for,
    _listen,
    _owner_execute,
    _Seeded,
    _seed_job,
    _unseed,
)
from tests.integration.test_migrations import _as_worker, _download_version


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings) -> None:
    await apply_migrations()


async def _add_requester(settings: Settings, seeded: _Seeded, user_id, state: str) -> None:
    await _owner_execute(
        settings,
        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
        "VALUES (:i, :j, :u, 'explicit_download', :s)",
        {"i": uuid.uuid4(), "j": seeded.job_id, "u": user_id, "s": state},
    )


async def _add_user(settings: Settings, tag: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    name = f"dvt-{tag}-{user_id.hex[:8]}"
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
        "created_at, updated_at) VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now())",
        {"id": user_id, "n": name},
    )
    return user_id


async def _drop_users(settings: Settings, user_ids: list[uuid.UUID]) -> None:
    for user_id in user_ids:
        await _owner_execute(settings, "DELETE FROM app_user WHERE id = :u", {"u": user_id})


_STATE_CHANGE = "UPDATE acquisition_job SET state = 'downloading', phase = 'fetching' WHERE id = :j"


async def test_update_de_estado_del_worker_sube_al_solicitante_active_y_avisa(
    test_db_env: Settings,
) -> None:
    seeded = await _seed_job(test_db_env)
    await _add_requester(test_db_env, seeded, seeded.user_id, "active")
    listener, received = await _listen(test_db_env)
    try:
        before = await _download_version(test_db_env, seeded.user_id)
        await _drain_for(received, seeded.user_id, _SILENCE_SECONDS)

        await _as_worker(test_db_env, _STATE_CHANGE, {"j": seeded.job_id})

        assert await _download_version(test_db_env, seeded.user_id) == before + 1
        payload = await asyncio.wait_for(received.get(), _DELIVERY_TIMEOUT_SECONDS)
        assert payload == str(seeded.user_id)
    finally:
        await listener.close()
        await _unseed(test_db_env, seeded)


async def test_job_compartido_sube_a_los_active_y_no_mueve_al_cancelled(
    test_db_env: Settings,
) -> None:
    seeded = await _seed_job(test_db_env)
    user_two = await _add_user(test_db_env, "u2")
    user_three = await _add_user(test_db_env, "u3")
    listener, received = await _listen(test_db_env)
    try:
        await _add_requester(test_db_env, seeded, seeded.user_id, "active")
        await _add_requester(test_db_env, seeded, user_two, "active")
        await _add_requester(test_db_env, seeded, user_three, "cancelled")
        users = (seeded.user_id, user_two, user_three)
        before = [await _download_version(test_db_env, user) for user in users]
        await _drain_for(received, seeded.user_id, _SILENCE_SECONDS)

        await _as_worker(test_db_env, _STATE_CHANGE, {"j": seeded.job_id})

        after = [await _download_version(test_db_env, user) for user in users]
        assert after == [before[0] + 1, before[1] + 1, before[2]]
        await asyncio.sleep(_SILENCE_SECONDS)
        notified = set()
        while not received.empty():
            notified.add(received.get_nowait())
        assert notified == {str(seeded.user_id), str(user_two)}
    finally:
        await listener.close()
        await _unseed(test_db_env, seeded)
        await _drop_users(test_db_env, [user_two, user_three])


@pytest.mark.parametrize(
    "assignment",
    [
        pytest.param("lease_expires_at = now() + interval '1 minute'", id="latido-del-lease"),
        pytest.param(
            "bytes_done = 10, bytes_total = 100, progress_updated_at = now()", id="progreso"
        ),
    ],
)
async def test_latido_y_progreso_no_suben_el_contador_ni_avisan(
    test_db_env: Settings, assignment: str
) -> None:
    seeded = await _seed_job(test_db_env)
    await _add_requester(test_db_env, seeded, seeded.user_id, "active")
    listener, received = await _listen(test_db_env)
    try:
        before = await _download_version(test_db_env, seeded.user_id)
        await _drain_for(received, seeded.user_id, _SILENCE_SECONDS)

        await _as_worker(
            test_db_env,
            f"UPDATE acquisition_job SET {assignment} WHERE id = :j",
            {"j": seeded.job_id},
        )

        assert await _download_version(test_db_env, seeded.user_id) == before
        assert await _drain_for(received, seeded.user_id, _SILENCE_SECONDS) == []
    finally:
        await listener.close()
        await _unseed(test_db_env, seeded)
