"""Reintento masivo de admin concurrente con el «Try again» de un solicitante (M24c-6 I8b, spec m24c §6.3.1 Decision 3).

Un job `failed` F con dos solicitantes: U (que hace «Try again» con `on_failed=retry`) y V. El admin
lanza el reintento masivo a la vez. Las dos rutas toman la clave 5 de U antes que nada, asi que se
serializan; el solapamiento se fuerza con eventos, no con `asyncio.gather` a pelo:

(a) el admin toma sus bloqueos primero: U espera la clave 5, y cuando entra, su solicitud ya esta
    movida al job vivo L del admin y converge con el: admin 200, U y V sobre L.
(b) U llega primero y se queda dentro de su transaccion (tras cerrar su fila sobre F) mientras el
    admin arranca: el admin espera la clave 5 de U y, al releer, el par (F, U) ya no existe, asi que
    el conjunto cambio -> 409 `downloads.retry_count_changed`; V sigue sobre F failed.

En los dos ordenes: un unico job vivo para la variante y U con exactamente una solicitud viva.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from melora.acquisition import failed_jobs_selection, store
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
#: Margen para que la otra peticion llegue a bloquearse en la clave 5 antes de soltar la puerta.
_SETTLE_S = 0.5
_DOWNLOADS_PATH = "/api/v1/me/downloads"


class _Scene:
    def __init__(self, admin: _Account, user_u: _Account, user_v: _Account, failed: uuid.UUID, expected: int,
                 track_id: uuid.UUID, variant_key: str) -> None:
        self.admin = admin
        self.user_u = user_u
        self.user_v = user_v
        self.failed = failed
        self.expected = expected
        self.track_id = track_id
        self.variant_key = variant_key


async def _scene(env: _Env, client: httpx.AsyncClient) -> _Scene:
    admin = await _account(env, "owner")
    user_u = await _account(env, "listener")
    user_v = await _account(env, "listener")
    failed = await _Seeder(env).job("failed", [(user_u, "active"), (user_v, "active")], failure_class="transient")
    track_id, variant_key = await _failed_identity(env, failed)
    expected = await _retryable(env, client, admin)
    assert expected == 1
    return _Scene(admin, user_u, user_v, failed, expected, track_id, variant_key)


async def _try_again(client: httpx.AsyncClient, scene: _Scene) -> httpx.Response:
    return await client.post(
        _DOWNLOADS_PATH,
        json={
            "track_id": str(scene.track_id),
            "variant_key": scene.variant_key,
            "origin": "explicit_download",
            "on_failed": "retry",
        },
        headers=scene.user_u.headers,
    )


async def _live_rows(env: _Env, user: _Account) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT job_id, state FROM job_requester WHERE user_id = :u AND state IN ('active', 'paused')",
        {"u": user.user_id},
    )


async def _assert_single_live_job(env: _Env, scene: _Scene) -> dict[str, Any]:
    jobs = await _jobs_for_track(env, scene.track_id)
    live = [job for job in jobs if job["state"] not in ("failed", "completed", "cancelled")]
    assert len(live) == 1, jobs
    assert [job["id"] for job in jobs if job["state"] == "failed"] == [scene.failed]
    return live[0]


async def test_admin_locks_first_user_waits_and_converges(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = await _scene(env, client)
    admin_locked = asyncio.Event()
    user_entered = asyncio.Event()
    original_select = failed_jobs_selection.lock_retryable_failed_jobs
    original_quota = store.lock_active_request_quota

    async def _select_then_wait_for_user(*args: object, **kwargs: object):
        selection = await original_select(*args, **kwargs)
        admin_locked.set()
        await asyncio.wait_for(user_entered.wait(), timeout=_WAIT_S)
        await asyncio.sleep(_SETTLE_S)  # U ya llamo a la clave 5 y esta bloqueado por la del admin
        return selection

    async def _quota_signalling(connection: object, *, user_id: uuid.UUID):
        if user_id == scene.user_u.user_id and admin_locked.is_set():
            user_entered.set()
        return await original_quota(connection, user_id=user_id)

    monkeypatch.setattr(failed_jobs_selection, "lock_retryable_failed_jobs", _select_then_wait_for_user)
    monkeypatch.setattr(store, "lock_active_request_quota", _quota_signalling)

    admin_task = asyncio.create_task(_post(client, scene.admin, scene.expected))
    await asyncio.wait_for(admin_locked.wait(), timeout=_WAIT_S)
    user_task = asyncio.create_task(_try_again(client, scene))
    admin_response, user_response = await asyncio.wait_for(asyncio.gather(admin_task, user_task), timeout=60)

    assert user_entered.is_set()
    assert admin_response.status_code == 200, admin_response.text
    assert admin_response.json() == {"retried_jobs": 1, "requesters": 2}
    assert user_response.status_code in (200, 201, 202), user_response.text
    live_job = await _assert_single_live_job(env, scene)
    assert await _live_rows(env, scene.user_u) == [{"job_id": live_job["id"], "state": "active"}]
    assert await _live_rows(env, scene.user_v) == [{"job_id": live_job["id"], "state": "active"}]
    assert set((await _requesters(env, scene.failed)).values()) == {"cancelled"}


async def test_user_first_admin_waits_and_gets_409(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = await _scene(env, client)
    user_in_transaction = asyncio.Event()
    admin_started = asyncio.Event()
    original_close = store.close_own_failed_requests
    original_select = failed_jobs_selection.lock_retryable_failed_jobs

    async def _close_then_hold(*args: object, **kwargs: object):
        closed = await original_close(*args, **kwargs)
        user_in_transaction.set()
        await asyncio.wait_for(admin_started.wait(), timeout=_WAIT_S)
        await asyncio.sleep(_SETTLE_S)  # el admin ya pidio la clave 5 de U, que U aun tiene
        return closed

    async def _select_signalling(*args: object, **kwargs: object):
        admin_started.set()
        return await original_select(*args, **kwargs)

    monkeypatch.setattr(store, "close_own_failed_requests", _close_then_hold)
    monkeypatch.setattr(failed_jobs_selection, "lock_retryable_failed_jobs", _select_signalling)

    user_task = asyncio.create_task(_try_again(client, scene))
    await asyncio.wait_for(user_in_transaction.wait(), timeout=_WAIT_S)
    admin_task = asyncio.create_task(_post(client, scene.admin, scene.expected))
    user_response, admin_response = await asyncio.wait_for(asyncio.gather(user_task, admin_task), timeout=60)

    assert user_response.status_code in (200, 201, 202), user_response.text
    assert admin_response.status_code == 409, admin_response.text
    assert admin_response.json()["code"] == "downloads.retry_count_changed"
    live_job = await _assert_single_live_job(env, scene)
    assert await _live_rows(env, scene.user_u) == [{"job_id": live_job["id"], "state": "active"}]
    # V no se movio: el admin no cambio nada.
    assert await _live_rows(env, scene.user_v) == [{"job_id": scene.failed, "state": "active"}]
    assert (await _requesters(env, scene.failed))[scene.user_u.user_id] == "cancelled"
    assert await _fetch(env, "SELECT 1 AS x FROM audit_event WHERE action = 'downloads.failed_jobs.retried'") == []


async def test_no_gate_both_orders_never_error(env: _Env, client: httpx.AsyncClient) -> None:
    """Sin puertas, `gather` puro: sea cual sea el orden de llegada, sin 5xx y un unico job vivo."""
    scene = await _scene(env, client)

    admin_response, user_response = await asyncio.wait_for(
        asyncio.gather(_post(client, scene.admin, scene.expected), _try_again(client, scene)), timeout=60
    )

    assert admin_response.status_code in (200, 409), admin_response.text
    assert user_response.status_code in (200, 201, 202), user_response.text
    live_job = await _assert_single_live_job(env, scene)
    assert await _live_rows(env, scene.user_u) == [{"job_id": live_job["id"], "state": "active"}]
    expected_v_job = live_job["id"] if admin_response.status_code == 200 else scene.failed
    assert await _live_rows(env, scene.user_v) == [{"job_id": expected_v_job, "state": "active"}]
