"""`PUT/DELETE /api/v1/admin/downloads/queue/pause` y `QueuePause` contra `melora_ci` (M24c-2 I5a).

Primera vez que la auditoria real (`downloads.queue.paused/resumed`), el `WHERE` idempotente, la relectura del
actor y el borrado de la cuenta que pauso se ejecutan contra Postgres. `acquisition_scheduler` es una fila unica
compartida con el resto de la bateria: se deja `admin_paused_at/_by` en NULL al terminar cada prueba.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from melora.acquisition import queue_pause as queue_pause_module
from melora.acquisition.queue_pause import QueuePause, QueuePauseDeniedError
from melora.identity.permission_store import PermissionStore
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    _fetch,
    client,
    env,
)

_PAUSE_PATH = "/api/v1/admin/downloads/queue/pause"
_QUEUE_PATH = "/api/v1/admin/downloads/queue"
_RESET_SQL = text("UPDATE acquisition_scheduler SET admin_paused_at = NULL, admin_paused_by = NULL WHERE id = 1")


@pytest.fixture(autouse=True)
async def _restore_scheduler(env: _Env):
    async with env.owner_engine.begin() as connection:
        await connection.execute(_RESET_SQL)
    try:
        yield
    finally:
        async with env.owner_engine.begin() as connection:
            await connection.execute(_RESET_SQL)


async def _scheduler(env: _Env) -> dict[str, Any]:
    return (await _fetch(env, "SELECT admin_paused_at, admin_paused_by FROM acquisition_scheduler WHERE id = 1", {}))[0]


async def _audit(env: _Env, action: str) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT actor_user_id, change_summary FROM audit_event WHERE action = :action",
        {"action": action},
    )


async def test_pause_and_resume_write_real_audit_rows(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")

    paused = await client.put(_PAUSE_PATH, headers=admin.headers)

    assert paused.status_code == 200, paused.text
    assert paused.json()["paused"] is True
    assert paused.json()["paused_by"]["user_id"] == str(admin.user_id)
    rows = await _audit(env, "downloads.queue.paused")
    assert len(rows) == 1
    assert rows[0]["actor_user_id"] == admin.user_id

    resumed = await client.delete(_PAUSE_PATH, headers=admin.headers)

    assert resumed.status_code == 200, resumed.text
    assert resumed.json() == {"paused": False, "paused_at": None, "paused_by": None}
    rows = await _audit(env, "downloads.queue.resumed")
    assert len(rows) == 1
    assert rows[0]["actor_user_id"] == admin.user_id
    paused_for_s = rows[0]["change_summary"]["paused_for_s"]
    assert isinstance(paused_for_s, int) and paused_for_s >= 0


async def test_pausing_twice_does_not_rewrite_who_or_when(env: _Env, client: httpx.AsyncClient) -> None:
    first = await _account(env, "admin")
    second = await _account(env, "admin")
    assert (await client.put(_PAUSE_PATH, headers=first.headers)).status_code == 200
    before = await _scheduler(env)

    response = await client.put(_PAUSE_PATH, headers=second.headers)

    assert response.status_code == 200, response.text
    assert response.json()["paused_by"]["user_id"] == str(first.user_id)
    assert await _scheduler(env) == before
    assert before["admin_paused_by"] == first.user_id
    rows = await _audit(env, "downloads.queue.paused")
    assert len(rows) == 1
    assert rows[0]["actor_user_id"] == first.user_id


async def test_resuming_what_is_not_paused_is_200_and_does_not_audit(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")

    response = await client.delete(_PAUSE_PATH, headers=admin.headers)

    assert response.status_code == 200, response.text
    assert response.json()["paused"] is False
    assert await _audit(env, "downloads.queue.resumed") == []


async def test_resume_is_idempotent_two_deletes_audit_once(env: _Env, client: httpx.AsyncClient) -> None:
    first = await _account(env, "admin")
    second = await _account(env, "admin")
    assert (await client.put(_PAUSE_PATH, headers=first.headers)).status_code == 200

    responses = await asyncio.gather(
        client.delete(_PAUSE_PATH, headers=first.headers),
        client.delete(_PAUSE_PATH, headers=second.headers),
    )

    for response in responses:
        assert response.status_code == 200, response.text
        assert response.json()["paused"] is False
    assert len(await _audit(env, "downloads.queue.resumed")) == 1


async def test_listener_gets_403_and_row_is_untouched(env: _Env, client: httpx.AsyncClient) -> None:
    listener = await _account(env, "listener")
    admin = await _account(env, "admin")

    put_denied = await client.put(_PAUSE_PATH, headers=listener.headers)
    assert put_denied.status_code == 403, put_denied.text
    assert (await _scheduler(env))["admin_paused_at"] is None

    assert (await client.put(_PAUSE_PATH, headers=admin.headers)).status_code == 200
    before = await _scheduler(env)
    delete_denied = await client.delete(_PAUSE_PATH, headers=listener.headers)

    assert delete_denied.status_code == 403, delete_denied.text
    assert await _scheduler(env) == before
    assert len(await _audit(env, "downloads.queue.paused")) == 1
    assert await _audit(env, "downloads.queue.resumed") == []


@pytest.mark.parametrize("operation", ["pause", "resume"])
@pytest.mark.parametrize(
    "change",
    [
        "status = 'disabled'",
        "role = 'listener'",
    ],
    ids=["deactivated", "demoted"],
)
async def test_service_rereads_actor_and_refuses_a_deactivated_or_demoted_admin(
    env: _Env, operation: str, change: str
) -> None:
    admin = await _account(env, "admin")
    if operation == "resume":
        async with env.owner_engine.begin() as connection:
            await connection.execute(text("UPDATE acquisition_scheduler SET admin_paused_at = now() WHERE id = 1"))
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(f"UPDATE app_user SET {change} WHERE id = :id"), {"id": admin.user_id})
    before = await _scheduler(env)
    service = QueuePause(env.app_engine, PermissionStore(env.app_engine))

    with pytest.raises(QueuePauseDeniedError):
        await getattr(service, operation)(actor_user_id=admin.user_id, actor_session_id=admin.session_id)

    assert await _scheduler(env) == before
    assert await _audit(env, "downloads.queue.paused") == []
    assert await _audit(env, "downloads.queue.resumed") == []


async def test_deleted_author_shows_as_deleted_account(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    author = await _account(env, "admin")
    assert (await client.put(_PAUSE_PATH, headers=author.headers)).status_code == 200
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE session SET reauth_at = now() WHERE id = :id"), {"id": owner.session_id}
        )

    deleted = await client.delete(f"/api/v1/admin/users/{author.user_id}", headers=owner.headers)
    assert deleted.status_code == 204, deleted.text

    response = await client.get(_QUEUE_PATH, headers=owner.headers)
    assert response.status_code == 200, response.text
    pause = response.json()["pause"]
    assert pause["paused"] is True
    assert pause["paused_by"] == {"deleted": True}
    assert (await _scheduler(env))["admin_paused_by"] == uuid.UUID(int=0)


async def test_audit_failure_returns_503_and_leaves_the_row(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = await _account(env, "admin")

    async def _failing_record(*_args: object, **_kwargs: object) -> None:
        raise SQLAlchemyError("auditoria rota")

    monkeypatch.setattr(queue_pause_module, "record", _failing_record)

    response = await client.put(_PAUSE_PATH, headers=admin.headers)

    assert response.status_code == 503, response.text
    assert (await _scheduler(env))["admin_paused_at"] is None
