"""I5b (M24c-2): pausar y reanudar la cola por HTTP llega al Listener como `downloads.changed`.

De principio a fin y por el stream real `GET /api/v1/events` contra `melora_ci`: un Listener con un job
`queued`, un admin que hace `PUT`/`DELETE` de `/admin/downloads/queue/pause`, el trigger 0066 emite
`melora_scheduler` y el hub de usuario relee (spec m24c 2.5). Pausar no sube la version de nadie, asi que
la unica via es ese aviso. El Listener tampoco debe recibir nunca `admin.downloads_queue.changed`.
Toda espera esta acotada; `_clean_queue` deja `acquisition_scheduler` como estaba.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import text

from tests.integration.test_account_events_stream_close import (  # noqa: F401  (fixtures por nombre)
    _http,
    _realtime_on,
    _running_app,
    _Stream,
    _streams,
)
from tests.integration.test_admin_downloads_queue import (  # noqa: F401  (fixtures por nombre)
    _clean_queue,
    _Seeder,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures por nombre)
    _account,
    _Env,
    env,
)

pytestmark = pytest.mark.asyncio

_PAUSE_PATH = "/api/v1/admin/downloads/queue/pause"
_CHANGED = "downloads.changed"
_ADMIN_EVENT = "admin.downloads_queue.changed"
_ARRIVAL_SECONDS = 3.0
_LISTENING_SETTLE_SECONDS = 0.5


@pytest.fixture(autouse=True)
async def _unpause_first(env: _Env, _clean_queue):
    """Se desmonta antes que `_clean_queue`, que restaura `admin_paused_at` sin `admin_paused_by` y chocaria
    con `ck_acquisition_scheduler_paused_by` si la prueba falla con la cola todavia pausada."""
    yield
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE acquisition_scheduler SET admin_paused_at = NULL, admin_paused_by = NULL WHERE id = 1")
        )


async def _next_changed(stream: _Stream, seen: list[str]) -> dict[str, Any] | None:
    """El siguiente `downloads.changed` en `_ARRIVAL_SECONDS`; anota en `seen` el nombre de todo lo leido."""

    async def read() -> dict[str, Any]:
        while True:
            name, data = await stream.call.next_block()
            seen.append(name)
            if name == _CHANGED:
                return data

    try:
        return await asyncio.wait_for(read(), _ARRIVAL_SECONDS)
    except asyncio.TimeoutError:
        return None


def _waits_of(data: dict[str, Any], job_id: Any) -> list[str]:
    return [row["queue_wait"] for row in data["upserts"] if row["job_id"] == str(job_id)]


async def test_pause_and_resume_reach_the_listener_as_downloads_changed(env: _Env) -> None:
    admin = await _account(env, "owner")
    listener = await _account(env, "listener")
    job_id = await _Seeder(env).job("queued", [(listener, "active")])
    async with _running_app(env) as app, _http(app) as client:
        stream = _Stream(app, listener, "listener")
        async with _streams(stream):
            await asyncio.sleep(_LISTENING_SETTLE_SECONDS)
            seen: list[str] = []

            assert (await client.put(_PAUSE_PATH, headers=admin.headers)).status_code == 200
            paused = await _next_changed(stream, seen)
            assert paused is not None, f"no llego downloads.changed al pausar en 3 s (visto: {seen})"
            assert _waits_of(paused, job_id) == ["paused_by_admin"], paused

            assert (await client.delete(_PAUSE_PATH, headers=admin.headers)).status_code == 200
            resumed = await _next_changed(stream, seen)
            assert resumed is not None, f"no llego downloads.changed al reanudar en 3 s (visto: {seen})"
            rows = _waits_of(resumed, job_id)
            assert len(rows) == 1 and rows[0] != "paused_by_admin", resumed

            assert _ADMIN_EVENT not in seen, seen
