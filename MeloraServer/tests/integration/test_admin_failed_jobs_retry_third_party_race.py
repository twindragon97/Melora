"""Reintento masivo de admin concurrente con la admision de un tercero (M24c-6 I8c, spec m24c §6.3.1, Decisiones 1 y 3).

Un job `failed` F con dos solicitantes U y V. W, una cuenta que NO es solicitante de F, pide la misma
pista/variante (`POST /me/downloads` normal). W no comparte clave 5 con el admin: lo unico que serializa
los dos INSERT es el indice unico parcial `ux_acquisition_job_active_per_variant`. Lo que hace correcto
el resultado es `create_job_if_absent` (ON CONFLICT DO NOTHING) y, si se pierde, `find_live_job`.

(a) W inserta su job y se queda dentro de su transaccion sin confirmar; el admin llega a su INSERT, que
    espera a W, hace DO NOTHING y converge con el job de W.
(b) el admin inserta y se queda sin confirmar; W espera y converge con el job del admin.
(c) `gather` sin puertas.

En todos: admin 200, W 2xx, UN job vivo para la variante con U, V y W dentro, y F failed con sus filas cancelled.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest

from melora.acquisition import store
from tests.integration.test_admin_downloads_queue import _Seeder, _clean_queue  # noqa: F401  (autouse)
from tests.integration.test_admin_failed_jobs_retry import (
    _failed_identity,
    _fetch,
    _jobs_for_track,
    _post,
    _requesters,
    _retryable,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    client,
    env,
)

_WAIT_S = 15
#: Margen para que el segundo INSERT llegue a bloquearse contra el primero antes de soltar la puerta.
_SETTLE_S = 0.5
_DOWNLOADS_PATH = "/api/v1/me/downloads"


class _Scene:
    def __init__(self, admin: _Account, user_u: _Account, user_v: _Account, user_w: _Account,
                 failed: uuid.UUID, expected: int, track_id: uuid.UUID, variant_key: str) -> None:
        self.admin = admin
        self.user_u = user_u
        self.user_v = user_v
        self.user_w = user_w
        self.failed = failed
        self.expected = expected
        self.track_id = track_id
        self.variant_key = variant_key


async def _scene(env: _Env, client: httpx.AsyncClient) -> _Scene:
    admin = await _account(env, "owner")
    user_u = await _account(env, "listener")
    user_v = await _account(env, "listener")
    user_w = await _account(env, "listener")
    failed = await _Seeder(env).job("failed", [(user_u, "active"), (user_v, "active")], failure_class="transient")
    track_id, variant_key = await _failed_identity(env, failed)
    expected = await _retryable(env, client, admin)
    assert expected == 1
    return _Scene(admin, user_u, user_v, user_w, failed, expected, track_id, variant_key)


async def _admit_third_party(client: httpx.AsyncClient, scene: _Scene) -> httpx.Response:
    return await client.post(
        _DOWNLOADS_PATH,
        json={"track_id": str(scene.track_id), "variant_key": scene.variant_key, "origin": "explicit_download"},
        headers=scene.user_w.headers,
    )


async def _live_rows(env: _Env, user: _Account) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT job_id, state FROM job_requester WHERE user_id = :u AND state IN ('active', 'paused')",
        {"u": user.user_id},
    )


async def _assert_converged(env: _Env, scene: _Scene) -> None:
    jobs = await _jobs_for_track(env, scene.track_id)
    live = [job for job in jobs if job["state"] not in ("failed", "completed", "cancelled")]
    assert len(live) == 1, jobs
    assert [job["id"] for job in jobs if job["state"] == "failed"] == [scene.failed]
    live_id = live[0]["id"]
    for user in (scene.user_u, scene.user_v, scene.user_w):
        assert await _live_rows(env, user) == [{"job_id": live_id, "state": "active"}], user
    assert set((await _requesters(env, scene.failed)).values()) == {"cancelled"}


def _first_caller_holds(
    monkeypatch: pytest.MonkeyPatch, first_inserted: asyncio.Event, second_arrived: asyncio.Event
) -> None:
    """La primera llamada a `create_job_if_absent` inserta y se queda sin confirmar hasta que la segunda
    llega a su propio INSERT (que entonces espera al indice unico); la segunda solo senala y sigue."""
    original: Callable[..., Awaitable[uuid.UUID | None]] = store.create_job_if_absent
    calls = 0

    async def _gated(*args: object, **kwargs: object) -> uuid.UUID | None:
        nonlocal calls
        calls += 1
        if calls == 1:
            created = await original(*args, **kwargs)
            first_inserted.set()
            await asyncio.wait_for(second_arrived.wait(), timeout=_WAIT_S)
            await asyncio.sleep(_SETTLE_S)  # la segunda ya esta bloqueada en el INSERT, esperando nuestro commit
            return created
        second_arrived.set()
        return await original(*args, **kwargs)

    monkeypatch.setattr(store, "create_job_if_absent", _gated)


async def test_third_party_inserts_first_admin_converges(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = await _scene(env, client)
    w_inserted = asyncio.Event()
    admin_arrived = asyncio.Event()
    _first_caller_holds(monkeypatch, w_inserted, admin_arrived)

    w_task = asyncio.create_task(_admit_third_party(client, scene))
    await asyncio.wait_for(w_inserted.wait(), timeout=_WAIT_S)
    admin_task = asyncio.create_task(_post(client, scene.admin, scene.expected))
    w_response, admin_response = await asyncio.wait_for(asyncio.gather(w_task, admin_task), timeout=60)

    assert admin_arrived.is_set()
    assert admin_response.status_code == 200, admin_response.text
    assert admin_response.json() == {"retried_jobs": 1, "requesters": 2}
    assert w_response.status_code in (200, 201, 202), w_response.text
    await _assert_converged(env, scene)


async def test_admin_inserts_first_third_party_converges(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = await _scene(env, client)
    admin_inserted = asyncio.Event()
    w_arrived = asyncio.Event()
    _first_caller_holds(monkeypatch, admin_inserted, w_arrived)

    admin_task = asyncio.create_task(_post(client, scene.admin, scene.expected))
    await asyncio.wait_for(admin_inserted.wait(), timeout=_WAIT_S)
    w_task = asyncio.create_task(_admit_third_party(client, scene))
    admin_response, w_response = await asyncio.wait_for(asyncio.gather(admin_task, w_task), timeout=60)

    assert w_arrived.is_set()
    assert admin_response.status_code == 200, admin_response.text
    assert admin_response.json() == {"retried_jobs": 1, "requesters": 2}
    assert w_response.status_code in (200, 201, 202), w_response.text
    await _assert_converged(env, scene)


async def test_no_gate_both_orders_converge(env: _Env, client: httpx.AsyncClient) -> None:
    scene = await _scene(env, client)

    admin_response, w_response = await asyncio.wait_for(
        asyncio.gather(_post(client, scene.admin, scene.expected), _admit_third_party(client, scene)), timeout=60
    )

    assert admin_response.status_code == 200, admin_response.text
    assert w_response.status_code in (200, 201, 202), w_response.text
    await _assert_converged(env, scene)
