"""`GET /api/v1/admin/downloads/queue/accounts/{user_id}` contra `melora_ci` (M24c-4 I7a, spec m24c §4.2 y §4.6).

El SQL `_ACCOUNT_JOBS_SQL` se ejecuta aqui contra Postgres: aislamiento por cuenta (un job de otra cuenta
no se ve), la pausa propia no cambia el `state`, y «N jobs» de la lista coincide con las filas de la ficha.
La limpieza de jobs y la fila unica del planificador las restaura la fixture `_clean_queue`.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import text

from tests.integration.test_admin_downloads_queue import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _clean_queue,
    _Seeder,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401
    _Account,
    _Env,
    _account,
    client,
    env,
)

_LIST_PATH = "/api/v1/admin/downloads/queue"
_JOB_KEYS = {"job_id", "track_id", "title", "artist", "artwork", "state", "progress", "prioritised"}
_BODY_KEYS = {"account", "jobs", "generated_at", "download_next_available"}
_ACCOUNT_KEYS = {"user_id", "display_name", "username"}


def _path(account: _Account | uuid.UUID) -> str:
    user_id = account.user_id if isinstance(account, _Account) else account
    return f"{_LIST_PATH}/accounts/{user_id}"


def _all_keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in _all_keys(item)}
    if isinstance(value, list):
        return {key for item in value for key in _all_keys(item)}
    return set()


async def _execute(env: _Env, sql: str, params: dict[str, Any]) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _get_jobs(client: httpx.AsyncClient, admin: _Account, account: _Account) -> list[dict[str, Any]]:
    response = await client.get(_path(account), headers=admin.headers)
    assert response.status_code == 200, response.text
    return response.json()["jobs"]


async def test_the_body_has_no_requester_count_other_accounts_origin_or_version(
    env: _Env, client: httpx.AsyncClient
) -> None:
    admin = await _account(env, "admin")
    joel = await _account(env, "listener")
    marta = await _account(env, "listener")
    seeder = _Seeder(env)
    await seeder.job("downloading", [(joel, "active"), (marta, "active")])
    await seeder.job("queued", [(joel, "active")])

    response = await client.get(_path(joel), headers=admin.headers)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == _BODY_KEYS
    assert set(body["account"]) == _ACCOUNT_KEYS
    assert len(body["jobs"]) == 2
    for job in body["jobs"]:
        assert set(job) == _JOB_KEYS
    forbidden = {"requesters", "requester_count", "requesters_count", "origin", "version", "accounts", "users"}
    assert not (_all_keys(body) & forbidden)
    assert str(marta.user_id) not in response.text


async def test_a_job_only_of_marta_is_not_in_joels_card_and_a_shared_one_is_in_both(
    env: _Env, client: httpx.AsyncClient
) -> None:
    admin = await _account(env, "admin")
    joel = await _account(env, "listener")
    marta = await _account(env, "listener")
    seeder = _Seeder(env)
    only_marta = await seeder.job("queued", [(marta, "active")])
    shared = await seeder.job("downloading", [(joel, "active"), (marta, "active")])

    joel_jobs = await _get_jobs(client, admin, joel)
    marta_jobs = await _get_jobs(client, admin, marta)

    assert [job["job_id"] for job in joel_jobs] == [str(shared)]
    assert {job["job_id"] for job in marta_jobs} == {str(shared), str(only_marta)}
    assert next(job for job in joel_jobs if job["job_id"] == str(shared)) == next(
        job for job in marta_jobs if job["job_id"] == str(shared)
    )


async def test_a_cancelled_row_of_joel_over_a_live_job_of_marta_is_not_in_joel(
    env: _Env, client: httpx.AsyncClient
) -> None:
    admin = await _account(env, "admin")
    joel = await _account(env, "listener")
    marta = await _account(env, "listener")
    seeder = _Seeder(env)
    await seeder.job("queued", [(joel, "cancelled"), (marta, "active")])

    assert await _get_jobs(client, admin, joel) == []
    assert len(await _get_jobs(client, admin, marta)) == 1


async def test_the_own_pause_of_joel_does_not_change_the_state(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")
    joel = await _account(env, "listener")
    seeder = _Seeder(env)
    running = await seeder.job("downloading", [(joel, "paused")])
    waiting = await seeder.job("queued", [(joel, "paused")])

    jobs = {job["job_id"]: job for job in await _get_jobs(client, admin, joel)}

    assert jobs[str(running)]["state"] == "downloading"
    assert jobs[str(waiting)]["state"] == "queued"


async def test_n_jobs_of_the_list_equals_the_rows_of_the_card(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")
    joel = await _account(env, "listener")
    marta = await _account(env, "listener")
    seeder = _Seeder(env)
    await seeder.job("downloading", [(joel, "active"), (marta, "active")])
    await seeder.job("queued", [(joel, "paused")])
    await seeder.job("paused", [(joel, "active")])
    await seeder.job("queued", [(joel, "cancelled"), (marta, "active")])  # no cuenta para joel
    await seeder.job("failed", [(joel, "active")], failure_class="not_found")  # no es vivo
    await seeder.job("awaiting_pick", [(joel, "active")])  # fuera de la cola

    listing = await client.get(_LIST_PATH, headers=admin.headers)

    assert listing.status_code == 200, listing.text
    entry = next(item for item in listing.json()["accounts"] if item["user_id"] == str(joel.user_id))
    jobs = await _get_jobs(client, admin, joel)
    assert entry["jobs"] == len(jobs) == 3


async def test_order_is_downloading_first_then_prioritised_queued(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")
    joel = await _account(env, "listener")
    seeder = _Seeder(env)
    plain = await seeder.job("queued", [(joel, "active")])
    prioritised = await seeder.job("queued", [(joel, "active")])
    running = await seeder.job("downloading", [(joel, "active")])
    await _execute(env, "UPDATE acquisition_job SET admin_priority = 1 WHERE id = :id", {"id": prioritised})

    jobs = await _get_jobs(client, admin, joel)

    assert [job["job_id"] for job in jobs] == [str(running), str(prioritised), str(plain)]
    assert [job["prioritised"] for job in jobs] == [False, True, False]


async def test_unknown_user_is_404_users_not_found(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")

    response = await client.get(_path(uuid.uuid4()), headers=admin.headers)

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "users.not_found"


async def test_an_account_without_jobs_is_200_with_an_empty_list(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")
    joel = await _account(env, "listener")

    response = await client.get(_path(joel), headers=admin.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["jobs"] == []
    assert body["account"]["user_id"] == str(joel.user_id)


async def test_a_listener_gets_403(env: _Env, client: httpx.AsyncClient) -> None:
    listener = await _account(env, "listener")
    other = await _account(env, "listener")

    response = await client.get(_path(other), headers=listener.headers)

    assert response.status_code == 403, response.text


async def test_artist_is_the_name_of_the_primary_artist(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")
    joel = await _account(env, "listener")
    seeder = _Seeder(env)
    job_id = await seeder.job("queued", [(joel, "active")])
    await _execute(
        env,
        "UPDATE artist SET name = 'Avantasia' WHERE id = "
        "(SELECT t.primary_artist_id FROM acquisition_job j JOIN track t ON t.id = j.track_id WHERE j.id = :id)",
        {"id": job_id},
    )

    jobs = await _get_jobs(client, admin, joel)

    assert jobs[0]["artist"] == "Avantasia"
