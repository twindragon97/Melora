"""`POST /api/v1/admin/downloads/failed-jobs/retry` contra `melora_ci` (M24c-6 I8a, spec m24c §6.2 y §6.3.1).

Sin concurrencia (las carreras son I8b/I8c). `expected` se lee siempre del `GET` de la cola.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import text

from tests.integration.test_admin_downloads_queue import _PATH as _QUEUE_PATH
from tests.integration.test_admin_downloads_queue import _Seeder, _clean_queue  # noqa: F401  (autouse)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    client,
    env,
)

_RETRY_PATH = "/api/v1/admin/downloads/failed-jobs/retry"
_AUDIT_ACTION = "downloads.failed_jobs.retried"


async def _fetch(env: _Env, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    async with env.owner_engine.begin() as connection:
        return [dict(row) for row in (await connection.execute(text(sql), params or {})).mappings().all()]


async def _execute(env: _Env, sql: str, params: dict[str, Any] | None = None) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(sql), params or {})


async def _retryable(env: _Env, client: httpx.AsyncClient, admin: _Account) -> int:
    response = await client.get(_QUEUE_PATH, headers=admin.headers)
    assert response.status_code == 200, response.text
    return response.json()["stats"]["retryable_failed"]


async def _post(client: httpx.AsyncClient, admin: _Account, expected: int) -> httpx.Response:
    return await client.post(_RETRY_PATH, json={"expected": expected}, headers=admin.headers)


async def _job(env: _Env, job_id: uuid.UUID) -> dict[str, Any]:
    return (await _fetch(env, "SELECT * FROM acquisition_job WHERE id = :id", {"id": job_id}))[0]


async def _requesters(env: _Env, job_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Estado de la fila de cada usuario en un job (a lo sumo una viva y puede haber cerradas)."""
    rows = await _fetch(
        env, "SELECT user_id, state FROM job_requester WHERE job_id = :id ORDER BY state", {"id": job_id}
    )
    return {row["user_id"]: row["state"] for row in rows}


async def _jobs_for_track(env: _Env, track_id: uuid.UUID) -> list[dict[str, Any]]:
    return await _fetch(env, "SELECT * FROM acquisition_job WHERE track_id = :t ORDER BY created_at, id", {"t": track_id})


async def _snapshot(env: _Env) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    jobs = await _fetch(env, "SELECT id, state, failure_class FROM acquisition_job ORDER BY id")
    rows = await _fetch(env, "SELECT id, job_id, user_id, state FROM job_requester ORDER BY id")
    return jobs, rows


async def _version(env: _Env, user: _Account) -> int:
    rows = await _fetch(env, "SELECT version FROM user_download_version WHERE user_id = :u", {"u": user.user_id})
    return rows[0]["version"] if rows else 0


async def _failed_identity(env: _Env, job_id: uuid.UUID) -> tuple[uuid.UUID, str]:
    row = await _job(env, job_id)
    return row["track_id"], row["variant_key"]


async def _insert_live_job(env: _Env, track_id: uuid.UUID, variant_key: str, requesters: list[tuple[_Account, str]]) -> uuid.UUID:
    job_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO acquisition_job (id, track_id, variant_key, state, created_at, first_eligible_at) "
                "VALUES (:id, :t, :v, 'queued', :now, :now)"
            ),
            {"id": job_id, "t": track_id, "v": variant_key, "now": now},
        )
        for account, state in requesters:
            await connection.execute(
                text(
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                    "VALUES (:id, :j, :u, 'explicit_download', :s)"
                ),
                {"id": uuid.uuid4(), "j": job_id, "u": account.user_id, "s": state},
            )
    return job_id


async def test_base_case_moves_requesters_keeping_pause_and_origin(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    user_b = await _account(env, "listener")
    seeder = _Seeder(env)
    first = await seeder.job("failed", [(user_a, "active"), (user_b, "paused")], failure_class="transient")
    second = await seeder.job("failed", [(user_a, "active")], failure_class="transient")
    # Orígenes y fechas distintos de los de defecto, para ver que se copian.
    stamp = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    await _execute(
        env,
        "UPDATE job_requester SET origin = 'play_confirm', requested_at = :ts WHERE job_id = :j AND user_id = :u",
        {"ts": stamp, "j": first, "u": user_b.user_id},
    )
    expected = await _retryable(env, client, admin)
    assert expected == 2

    response = await _post(client, admin, expected)

    assert response.status_code == 200, response.text
    assert response.json() == {"retried_jobs": 2, "requesters": 3}
    for failed_id in (first, second):
        assert (await _job(env, failed_id))["state"] == "failed"
        assert set((await _requesters(env, failed_id)).values()) == {"cancelled"}
        track_id, variant_key = await _failed_identity(env, failed_id)
        new_jobs = [j for j in await _jobs_for_track(env, track_id) if j["id"] != failed_id]
        assert len(new_jobs) == 1 and new_jobs[0]["state"] == "queued" and new_jobs[0]["variant_key"] == variant_key
    track_id, _ = await _failed_identity(env, first)
    target = next(j for j in await _jobs_for_track(env, track_id) if j["id"] != first)
    assert await _requesters(env, target["id"]) == {user_a.user_id: "active", user_b.user_id: "paused"}
    moved_b = (
        await _fetch(
            env,
            "SELECT origin, requested_at FROM job_requester WHERE job_id = :j AND user_id = :u",
            {"j": target["id"], "u": user_b.user_id},
        )
    )[0]
    assert moved_b["origin"] == "play_confirm"
    assert moved_b["requested_at"] == stamp
    assert await _retryable(env, client, admin) == 0


async def test_exclusions_are_not_touched(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    seeder = _Seeder(env)
    retried = await seeder.job("failed", [(user_a, "active")], failure_class="transient")
    not_found = await seeder.job("failed", [(user_a, "active")], failure_class="not_found")
    poison = await seeder.job("failed", [(user_a, "active")], failure_class="poison")
    all_cancelled = await seeder.job("failed", [(user_a, "cancelled")], failure_class="transient")
    available = await seeder.job("failed", [(user_a, "active")], failure_class="transient", has_available_asset=True)
    untouched = (not_found, poison, all_cancelled, available)
    before = {job_id: (await _job(env, job_id), await _requesters(env, job_id)) for job_id in untouched}
    expected = await _retryable(env, client, admin)
    assert expected == 1

    response = await _post(client, admin, expected)

    assert response.status_code == 200, response.text
    assert response.json() == {"retried_jobs": 1, "requesters": 1}
    assert await _requesters(env, retried) == {user_a.user_id: "cancelled"}
    for job_id in untouched:
        assert (await _job(env, job_id), await _requesters(env, job_id)) == before[job_id]
        track_id, _ = await _failed_identity(env, job_id)
        assert len(await _jobs_for_track(env, track_id)) == 1


async def test_expected_mismatch_returns_409_and_changes_nothing(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    seeder = _Seeder(env)
    await seeder.job("failed", [(user_a, "active")], failure_class="transient")
    await seeder.job("failed", [(user_a, "active")], failure_class="transient")
    before = await _snapshot(env)
    version_before = await _version(env, user_a)
    audits_before = await _fetch(env, "SELECT id FROM audit_event WHERE action = :a", {"a": _AUDIT_ACTION})

    response = await _post(client, admin, 5)

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "downloads.retry_count_changed"
    assert body["retryable_failed"] == 2
    assert await _snapshot(env) == before
    assert await _version(env, user_a) == version_before
    assert await _fetch(env, "SELECT id FROM audit_event WHERE action = :a", {"a": _AUDIT_ACTION}) == audits_before


async def test_live_job_of_another_user_absorbs_requesters_without_new_job(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    user_b = await _account(env, "listener")
    user_c = await _account(env, "listener")
    seeder = _Seeder(env)
    failed = await seeder.job("failed", [(user_a, "active"), (user_b, "paused")], failure_class="transient")
    track_id, variant_key = await _failed_identity(env, failed)
    live = await _insert_live_job(env, track_id, variant_key, [(user_c, "active")])
    expected = await _retryable(env, client, admin)
    assert expected == 1

    response = await _post(client, admin, expected)

    assert response.status_code == 200, response.text
    assert response.json() == {"retried_jobs": 1, "requesters": 2}
    jobs = await _jobs_for_track(env, track_id)
    assert {j["id"] for j in jobs} == {failed, live}
    assert await _requesters(env, live) == {
        user_a.user_id: "active",
        user_b.user_id: "paused",
        user_c.user_id: "active",
    }
    assert set((await _requesters(env, failed)).values()) == {"cancelled"}


async def test_user_with_live_row_in_target_keeps_theirs(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    user_b = await _account(env, "listener")
    seeder = _Seeder(env)
    failed = await seeder.job("failed", [(user_a, "active"), (user_b, "active")], failure_class="transient")
    track_id, variant_key = await _failed_identity(env, failed)
    # A ya tiene fila viva (en pausa) en L: la suya prevalece sobre la `active` de F.
    live = await _insert_live_job(env, track_id, variant_key, [(user_a, "paused")])
    expected = await _retryable(env, client, admin)

    response = await _post(client, admin, expected)

    assert response.status_code == 200, response.text
    assert await _requesters(env, live) == {user_a.user_id: "paused", user_b.user_id: "active"}
    live_rows = await _fetch(
        env,
        "SELECT user_id FROM job_requester WHERE job_id = :j AND state IN ('active', 'paused')",
        {"j": live},
    )
    assert len(live_rows) == 2
    assert set((await _requesters(env, failed)).values()) == {"cancelled"}


async def test_download_version_rises_for_every_moved_user_including_paused(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    user_b = await _account(env, "listener")
    bystander = await _account(env, "listener")
    seeder = _Seeder(env)
    await seeder.job("failed", [(user_a, "active"), (user_b, "paused")], failure_class="transient")
    expected = await _retryable(env, client, admin)
    before = {user.user_id: await _version(env, user) for user in (user_a, user_b, bystander)}

    response = await _post(client, admin, expected)

    assert response.status_code == 200, response.text
    assert await _version(env, user_a) > before[user_a.user_id]
    assert await _version(env, user_b) > before[user_b.user_id]
    assert await _version(env, bystander) == before[bystander.user_id]


async def _insert_bulk_item(env: _Env, user: _Account, track_id: uuid.UUID, variant_key: str, job_id: uuid.UUID, state: str) -> uuid.UUID:
    bulk_id = uuid.uuid4()
    item_id = uuid.uuid4()
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, state, item_count) "
                "VALUES (:id, :u, 'playlist', :r, 'active', 1)"
            ),
            {"id": bulk_id, "u": user.user_id, "r": f"ref-{bulk_id}"},
        )
        await connection.execute(
            text(
                "INSERT INTO bulk_download_item (id, bulk_id, position, track_id, variant_key, "
                "display_snapshot, job_id, state) VALUES (:id, :b, 0, :t, :v, CAST(:snap AS jsonb), :j, :s)"
            ),
            {"id": item_id, "b": bulk_id, "t": track_id, "v": variant_key, "snap": json.dumps({}), "j": job_id, "s": state},
        )
    return item_id


async def test_active_bulk_item_is_repointed_and_failed_item_is_not(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    seeder = _Seeder(env)
    failed = await seeder.job("failed", [(user_a, "active")], failure_class="transient")
    track_id, variant_key = await _failed_identity(env, failed)
    active_item = await _insert_bulk_item(env, user_a, track_id, variant_key, failed, "active")
    failed_item = await _insert_bulk_item(env, user_a, track_id, variant_key, failed, "failed")
    expected = await _retryable(env, client, admin)

    response = await _post(client, admin, expected)

    assert response.status_code == 200, response.text
    target = next(j for j in await _jobs_for_track(env, track_id) if j["id"] != failed)
    items = {
        row["id"]: row
        for row in await _fetch(env, "SELECT id, job_id, state FROM bulk_download_item WHERE id IN (:a, :f)", {"a": active_item, "f": failed_item})
    }
    assert items[active_item]["job_id"] == target["id"] and items[active_item]["state"] == "active"
    assert items[failed_item]["job_id"] == failed and items[failed_item]["state"] == "failed"


async def test_audit_event_has_only_counts(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "owner")
    user_a = await _account(env, "listener")
    user_b = await _account(env, "listener")
    seeder = _Seeder(env)
    await seeder.job("failed", [(user_a, "active"), (user_b, "paused")], failure_class="transient")
    await seeder.job("failed", [(user_a, "active")], failure_class="transient")
    known = {row["id"] for row in await _fetch(env, "SELECT id FROM audit_event WHERE action = :a", {"a": _AUDIT_ACTION})}
    expected = await _retryable(env, client, admin)

    response = await _post(client, admin, expected)

    assert response.status_code == 200, response.text
    events = [
        row
        for row in await _fetch(env, "SELECT * FROM audit_event WHERE action = :a", {"a": _AUDIT_ACTION})
        if row["id"] not in known
    ]
    assert len(events) == 1
    assert events[0]["change_summary"] == {"jobs": 2, "requesters": 3}
    assert str(user_a.user_id) not in json.dumps(events[0]["change_summary"])
    assert str(user_b.user_id) not in json.dumps(events[0]["change_summary"])
