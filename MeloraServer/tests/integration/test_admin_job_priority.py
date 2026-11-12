"""`PUT`/`DELETE /api/v1/admin/downloads/jobs/{id}/priority` contra `melora_ci` (M24c-7 I9a, spec m24c §7.3 a §7.5)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import text

from tests.integration.test_admin_downloads_queue import _Seeder, _clean_queue  # noqa: F401  (autouse)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    client,
    env,
)

_ACCOUNT_PATH = "/api/v1/admin/downloads/queue/accounts/{user_id}"
_SET_ACTION = "downloads.job.prioritised"
_CLEAR_ACTION = "downloads.job.priority_removed"


def _path(job_id: object) -> str:
    return f"/api/v1/admin/downloads/jobs/{job_id}/priority"


async def _fetch(env: _Env, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    async with env.owner_engine.begin() as connection:
        return [dict(row) for row in (await connection.execute(text(sql), params or {})).mappings().all()]


async def _priority(env: _Env, job_id: uuid.UUID) -> int | None:
    rows = await _fetch(env, "SELECT admin_priority FROM acquisition_job WHERE id = :id", {"id": job_id})
    return rows[0]["admin_priority"]


async def _audit(env: _Env, job_id: uuid.UUID, action: str | None = None) -> list[dict[str, Any]]:
    rows = await _fetch(env, "SELECT * FROM audit_event WHERE resource_id = :r ORDER BY occurred_at", {"r": str(job_id)})
    return [row for row in rows if action is None or row["action"] == action]


async def _version(env: _Env, user: _Account) -> int:
    rows = await _fetch(env, "SELECT version FROM user_download_version WHERE user_id = :u", {"u": user.user_id})
    return rows[0]["version"] if rows else 0


async def test_put_on_queued_job_sets_priority_and_audits_without_touching_versions(
    env: _Env, client: httpx.AsyncClient
) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    user_b = await _account(env, "listener")
    job = await _Seeder(env).job("queued", [(user_a, "active"), (user_b, "paused")])
    versions = {u.user_id: await _version(env, u) for u in (user_a, user_b)}

    response = await client.put(_path(job), headers=admin.headers)

    assert response.status_code == 200, response.text
    assert response.json() == {"job_id": str(job), "prioritised": True}
    assert await _priority(env, job) == 1
    events = await _audit(env, job)
    assert len(events) == 1
    event = events[0]
    assert event["action"] == _SET_ACTION
    assert event["resource_type"] == "acquisition_job"
    assert str(event["resource_id"]) == str(job)
    assert event["target_user_id"] is None
    assert not event["change_summary"]
    assert {u.user_id: await _version(env, u) for u in (user_a, user_b)} == versions


async def test_put_on_downloading_job_is_409_and_changes_nothing(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user = await _account(env, "listener")
    job = await _Seeder(env).job("downloading", [(user, "active")])

    response = await client.put(_path(job), headers=admin.headers)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "downloads.job_not_queued"
    assert await _priority(env, job) is None
    assert await _audit(env, job) == []


async def test_cancelled_only_requester_is_404_but_paused_counts(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user = await _account(env, "listener")
    seeder = _Seeder(env)
    dead = await seeder.job("queued", [(user, "cancelled")])
    paused = await seeder.job("queued", [(user, "paused")])

    dead_response = await client.put(_path(dead), headers=admin.headers)
    paused_response = await client.put(_path(paused), headers=admin.headers)

    assert dead_response.status_code == 404, dead_response.text
    assert dead_response.json()["code"] == "downloads.job_not_found"
    assert await _priority(env, dead) is None
    assert await _audit(env, dead) == []
    assert paused_response.status_code == 200, paused_response.text
    assert await _priority(env, paused) == 1


async def test_missing_job_is_404(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")

    response = await client.put(_path(uuid.uuid4()), headers=admin.headers)

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "downloads.job_not_found"


async def test_delete_on_downloading_prioritised_job_clears_and_audits(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user = await _account(env, "listener")
    job = await _Seeder(env).job("downloading", [(user, "active")])
    async with env.owner_engine.begin() as connection:
        await connection.execute(text("UPDATE acquisition_job SET admin_priority = 1 WHERE id = :id"), {"id": job})

    response = await client.delete(_path(job), headers=admin.headers)

    assert response.status_code == 200, response.text
    assert response.json() == {"job_id": str(job), "prioritised": False}
    assert await _priority(env, job) is None
    events = await _audit(env, job)
    assert [e["action"] for e in events] == [_CLEAR_ACTION]
    assert str(events[0]["resource_id"]) == str(job)
    assert events[0]["target_user_id"] is None


async def test_repeats_are_200_without_new_audit(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user = await _account(env, "listener")
    job = await _Seeder(env).job("queued", [(user, "active")])

    assert (await client.put(_path(job), headers=admin.headers)).status_code == 200
    again_put = await client.put(_path(job), headers=admin.headers)
    assert again_put.status_code == 200 and again_put.json()["prioritised"] is True
    assert len(await _audit(env, job, _SET_ACTION)) == 1

    assert (await client.delete(_path(job), headers=admin.headers)).status_code == 200
    again_delete = await client.delete(_path(job), headers=admin.headers)
    assert again_delete.status_code == 200 and again_delete.json()["prioritised"] is False
    assert len(await _audit(env, job, _CLEAR_ACTION)) == 1
    assert await _priority(env, job) is None


async def test_listener_is_403_and_non_uuid_is_404(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    listener = await _account(env, "listener")
    job = await _Seeder(env).job("queued", [(listener, "active")])

    put = await client.put(_path(job), headers=listener.headers)
    delete = await client.delete(_path(job), headers=listener.headers)
    bad = await client.put(_path("not-a-uuid"), headers=admin.headers)

    assert put.status_code == 403, put.text
    assert delete.status_code == 403, delete.text
    assert await _priority(env, job) is None
    assert await _audit(env, job) == []
    assert bad.status_code == 404, bad.text
    assert bad.json()["code"] == "downloads.job_not_found"


async def test_account_detail_shows_prioritised_for_every_requester(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    user_b = await _account(env, "listener")
    job = await _Seeder(env).job("queued", [(user_a, "active"), (user_b, "paused")])

    assert (await client.put(_path(job), headers=admin.headers)).status_code == 200

    for user in (user_a, user_b):
        response = await client.get(_ACCOUNT_PATH.format(user_id=user.user_id), headers=admin.headers)
        assert response.status_code == 200, response.text
        jobs = {entry["job_id"]: entry for entry in response.json()["jobs"]}
        assert jobs[str(job)]["prioritised"] is True
