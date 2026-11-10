"""I4 (M24c-1b): `admin.downloads_queue.changed` por el stream real `GET /api/v1/events` contra `melora_ci`.

Una app real (`create_app` con `lifespan` y escucha `LISTEN`), un stream por cuenta y el cambio hecho en
`acquisition_scheduler` desde el propietario de pruebas (`melora_app` solo tiene SELECT), de modo que el
trigger 0066 emite `melora_scheduler` y el hub de admin relee. Toda espera esta acotada.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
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
    _set_scheduler,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures por nombre)
    _account,
    _Env,
    env,
)

pytestmark = pytest.mark.asyncio

_QUEUE_PATH = "/api/v1/admin/downloads/queue"
_PAUSE_PATH = "/api/v1/admin/downloads/queue/pause"
_UNPAUSE_SQL = text("UPDATE acquisition_scheduler SET admin_paused_at = NULL, admin_paused_by = NULL WHERE id = 1")
_EVENT = "admin.downloads_queue.changed"
_ARRIVAL_SECONDS = 3.0
_QUIET_SECONDS = 3.0
_LISTENING_SETTLE_SECONDS = 0.5
# Dentro del CHECK 1..4 de la 0067 y distinto del valor por defecto (2), para que el trigger dispare.
_NEW_PARALLEL = 3


async def _event_within(stream: _Stream, seconds: float) -> dict[str, Any] | None:
    """El siguiente `admin.downloads_queue.changed` en `seconds`, o `None` si no llega."""

    async def read() -> dict[str, Any]:
        while True:
            name, data = await stream.call.next_block()
            if name == _EVENT:
                return data

    try:
        return await asyncio.wait_for(read(), seconds)
    except asyncio.TimeoutError:
        return None


async def _change_scheduler(env: _Env) -> None:
    await _set_scheduler(env, f"max_parallel_jobs = {_NEW_PARALLEL}")


def _parallel_of(data: dict[str, Any]) -> Any:
    return data["max_parallel_jobs"]


async def test_an_admin_with_interest_receives_the_event(env: _Env) -> None:
    admin = await _account(env, "owner")
    async with _running_app(env) as app, _http(app) as client:
        stream = _Stream(app, admin, "admin")
        async with _streams(stream):
            assert (await client.get(_QUEUE_PATH, headers=admin.headers)).status_code == 200
            await asyncio.sleep(_LISTENING_SETTLE_SECONDS)
            await _change_scheduler(env)
            data = await _event_within(stream, _ARRIVAL_SECONDS)
            assert data is not None, "no llego admin.downloads_queue.changed en 3 s"
            assert _parallel_of(data) == _NEW_PARALLEL, data
            body = (await client.get(_QUEUE_PATH, headers=admin.headers)).json()
            assert {k: v for k, v in data.items() if k != "generated_at"} == {
                k: v for k, v in body.items() if k != "generated_at"
            }


async def test_a_listener_never_receives_the_event(env: _Env) -> None:
    admin = await _account(env, "owner")
    listener = await _account(env, "listener")
    async with _running_app(env) as app, _http(app) as client:
        admin_stream = _Stream(app, admin, "admin")
        listener_stream = _Stream(app, listener, "listener")
        async with _streams(admin_stream, listener_stream):
            assert (await client.get(_QUEUE_PATH, headers=admin.headers)).status_code == 200
            assert (await client.get(_QUEUE_PATH, headers=listener.headers)).status_code == 403
            await asyncio.sleep(_LISTENING_SETTLE_SECONDS)
            await _change_scheduler(env)
            # Control: el admin si lo recibe, asi que la ausencia en el listener no es una escucha sorda.
            assert await _event_within(admin_stream, _ARRIVAL_SECONDS) is not None
            assert await _event_within(listener_stream, _QUIET_SECONDS) is None


async def test_deleting_the_account_that_paused_notifies_the_other_admin(env: _Env) -> None:
    """El trigger 0066 no mira `admin_paused_by`: solo el `pg_notify` de `user_deletion` hace llegar el cambio.

    A no tiene descargas, asi que `melora_downloads` no marca sucio el hub y el aviso nuevo es la unica via.
    """
    owner = await _account(env, "owner")
    pauser = await _account(env, "admin")
    watcher = await _account(env, "admin")
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE session SET reauth_at = now() WHERE id = :id"), {"id": owner.session_id}
        )
    try:
        async with _running_app(env) as app, _http(app) as client:
            assert (await client.put(_PAUSE_PATH, headers=pauser.headers)).status_code == 200
            await asyncio.sleep(_LISTENING_SETTLE_SECONDS)
            stream = _Stream(app, watcher, "watcher")
            async with _streams(stream):
                assert (await client.get(_QUEUE_PATH, headers=watcher.headers)).status_code == 200
                await asyncio.sleep(_LISTENING_SETTLE_SECONDS)
                while await _event_within(stream, _QUIET_SECONDS) is not None:
                    pass  # vaciar lo que haya dejado la pausa antes de borrar

                deleted = await client.delete(f"/api/v1/admin/users/{pauser.user_id}", headers=owner.headers)
                assert deleted.status_code == 204, deleted.text

                data = await _event_within(stream, _ARRIVAL_SECONDS)
                assert data is not None, "no llego admin.downloads_queue.changed al borrar a quien pauso"
                assert data["pause"]["paused"] is True
                assert data["pause"]["paused_by"] == {"deleted": True}, data
    finally:
        async with env.owner_engine.begin() as connection:
            await connection.execute(_UNPAUSE_SQL)


async def test_register_false_receives_nothing(env: _Env) -> None:
    admin = await _account(env, "owner")
    async with _running_app(env) as app, _http(app) as client:
        stream = _Stream(app, admin, "admin")
        async with _streams(stream):
            response = await client.get(_QUEUE_PATH, params={"register": "false"}, headers=admin.headers)
            assert response.status_code == 200
            await asyncio.sleep(_LISTENING_SETTLE_SECONDS)
            await _change_scheduler(env)
            assert await _event_within(stream, _QUIET_SECONDS) is None


async def test_a_demoted_admin_stops_receiving_the_event(env: _Env) -> None:
    owner = await _account(env, "owner")
    admin = await _account(env, "admin")
    async with _running_app(env) as app, _http(app) as client:
        first = _Stream(app, admin, "admin-before")
        async with _streams(first):
            assert (await client.get(_QUEUE_PATH, headers=admin.headers)).status_code == 200
            interest = app.state.realtime.admin_queue_interest
            assert admin.session_id in interest.sessions()
            response = await client.put(
                f"/api/v1/admin/users/{admin.user_id}/role", headers=owner.headers, json={"role": "listener"}
            )
            assert response.status_code in (200, 204), response.text

            async def interest_forgotten() -> None:
                while admin.session_id in interest.sessions():
                    await asyncio.sleep(0.05)

            # Antes de cualquier GET posterior: el borrado lo hace `account.permissions_changed`, no el 403.
            await asyncio.wait_for(interest_forgotten(), _ARRIVAL_SECONDS)
        assert (await client.get(_QUEUE_PATH, headers=admin.headers)).status_code == 403
        reopened = _Stream(app, admin, "admin-after")
        async with _streams(reopened):
            await _change_scheduler(env)
            assert await _event_within(reopened, _QUIET_SECONDS) is None
