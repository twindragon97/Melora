"""I7b (M24c-4): `admin.downloads_account.changed` y `admin.download.progress` por el stream real contra `melora_ci`.

Una app real con su escucha `LISTEN`, un stream por admin y el cambio hecho en la base desde el propietario de
pruebas. Contrato: spec m24c-downloads §4.3 y tabla §4.6. Toda espera esta acotada.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from melora.acquisition.models import JobPhase
from melora.realtime.listener import ProgressNotice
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
from tests.integration.test_admin_queue_realtime import _ARRIVAL_SECONDS, _LISTENING_SETTLE_SECONDS
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures por nombre)
    _Account,
    _account,
    _Env,
    env,
)

pytestmark = pytest.mark.asyncio

_ACCOUNT_EVENT = "admin.downloads_account.changed"
_PROGRESS_EVENT = "admin.download.progress"
_QUIET_SECONDS = 2.5
_LIST_PATH = "/api/v1/admin/downloads/queue"


def _path(account: _Account) -> str:
    return f"{_LIST_PATH}/accounts/{account.user_id}"


async def _next_of(stream: _Stream, name: str, seconds: float) -> dict[str, Any] | None:
    """El siguiente evento llamado `name` en `seconds`, o `None`."""

    async def read() -> dict[str, Any]:
        while True:
            seen, data = await stream.call.next_block()
            if seen == name:
                return data

    try:
        return await asyncio.wait_for(read(), seconds)
    except asyncio.TimeoutError:
        return None


async def _account_event_with(stream: _Stream, job_id: object, seconds: float) -> dict[str, Any] | None:
    """El primer `admin.downloads_account.changed` cuyo cuerpo trae `job_id`, o `None`."""

    async def read() -> dict[str, Any]:
        while True:
            data = await _next_of(stream, _ACCOUNT_EVENT, seconds)
            if data is None:
                raise asyncio.TimeoutError
            if str(job_id) in {job["job_id"] for job in data["jobs"]}:
                return data

    try:
        return await asyncio.wait_for(read(), seconds)
    except asyncio.TimeoutError:
        return None


async def _watch(client: httpx.AsyncClient, stream: _Stream, account: _Account) -> dict[str, Any]:
    """GET de la ficha (anota interes) y espera a la primera foto del hub."""
    response = await client.get(_path(account), headers=stream.who.headers)
    assert response.status_code == 200, response.text
    first = await _next_of(stream, _ACCOUNT_EVENT, _ARRIVAL_SECONDS)
    assert first is not None, f"[{stream.label}] sin primera foto de la ficha"
    return first


def _notice(job_id: object, seq: int = 1) -> ProgressNotice:
    return ProgressNotice(
        job_id=job_id,  # type: ignore[arg-type]
        attempt_no=1,
        seq=seq,
        bytes_done=10,
        bytes_total=100,
        phase=JobPhase.FETCHING,
    )


async def test_only_the_admin_watching_joel_receives_the_change_of_a_job_of_joel(env: _Env) -> None:
    watcher_joel = await _account(env, "admin")
    watcher_marta = await _account(env, "owner")
    joel = await _account(env, "listener")
    marta = await _account(env, "listener")
    seeder = _Seeder(env)
    async with _running_app(env) as app, _http(app) as client:
        stream_joel = _Stream(app, watcher_joel, "watches-joel")
        stream_marta = _Stream(app, watcher_marta, "watches-marta")
        async with _streams(stream_joel, stream_marta):
            await _watch(client, stream_joel, joel)
            await _watch(client, stream_marta, marta)
            await asyncio.sleep(_LISTENING_SETTLE_SECONDS)

            new_job = await seeder.job("queued", [(joel, "active")])

            data = await _account_event_with(stream_joel, new_job, _ARRIVAL_SECONDS * 2)
            assert data is not None, "no llego admin.downloads_account.changed con el job nuevo de joel"
            assert data["account"]["user_id"] == str(joel.user_id)
            assert "version" not in data
            # Control: el de joel si lo recibio, asi que la ausencia en el de marta no es una escucha sorda.
            assert await _account_event_with(stream_marta, new_job, _QUIET_SECONDS) is None


async def test_switching_account_replaces_the_interest_of_the_session(env: _Env) -> None:
    switcher = await _account(env, "admin")
    control = await _account(env, "owner")
    joel = await _account(env, "listener")
    marta = await _account(env, "listener")
    seeder = _Seeder(env)
    async with _running_app(env) as app, _http(app) as client:
        stream_switcher = _Stream(app, switcher, "switcher")
        stream_control = _Stream(app, control, "control-joel")
        async with _streams(stream_switcher, stream_control):
            await _watch(client, stream_switcher, joel)
            await _watch(client, stream_switcher, marta)
            await _watch(client, stream_control, joel)
            await asyncio.sleep(_LISTENING_SETTLE_SECONDS)

            new_job = await seeder.job("queued", [(joel, "active")])

            assert await _account_event_with(stream_control, new_job, _ARRIVAL_SECONDS * 2) is not None, (
                "el control que mira a joel no recibio el cambio"
            )
            assert await _account_event_with(stream_switcher, new_job, _QUIET_SECONDS) is None


async def test_progress_of_a_job_of_joel_only_reaches_the_session_watching_joel(env: _Env) -> None:
    watcher_joel = await _account(env, "admin")
    watcher_marta = await _account(env, "owner")
    joel = await _account(env, "listener")
    marta = await _account(env, "listener")
    seeder = _Seeder(env)
    running = await seeder.job("downloading", [(joel, "active")])
    await seeder.job("queued", [(marta, "active")])
    async with _running_app(env) as app, _http(app) as client:
        stream_joel = _Stream(app, watcher_joel, "watches-joel")
        stream_marta = _Stream(app, watcher_marta, "watches-marta")
        async with _streams(stream_joel, stream_marta):
            await _watch(client, stream_joel, joel)
            await _watch(client, stream_marta, marta)
            await asyncio.sleep(_LISTENING_SETTLE_SECONDS)

            app.state.realtime.hubs.notify_progress(_notice(running))

            data = await _next_of(stream_joel, _PROGRESS_EVENT, _ARRIVAL_SECONDS)
            assert data is not None, "no llego admin.download.progress a quien mira a joel"
            assert data["job_id"] == str(running)
            assert (data["bytes_done"], data["bytes_total"], data["seq"], data["attempt"]) == (10, 100, 1, 1)
            assert "version" not in data
            assert await _next_of(stream_marta, _PROGRESS_EVENT, _QUIET_SECONDS) is None
