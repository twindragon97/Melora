"""`GET /api/v1/admin/status/lastfm-cache` contra `melora_ci` (M24b I2, spec m24b-instance.md §2.2).

La peticion va por la app real, que lee con el rol `melora_app`: si la migracion 0069 no le diera
`SELECT (measured_at)`, la ruta daria 503. Se siembra con el rol propietario.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text

from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Env,
    _account,
    client,
    env,
)

_PATH = "/api/v1/admin/status/lastfm-cache"
_BODY_KEYS = {
    "lastfm_configured",
    "measured_at",
    "total_bytes",
    "eviction_threshold_bytes",
    "quota_bytes",
    "shared",
    "private_bytes",
}
_SHARED_KEYS = {"category", "bytes", "quota_bytes", "frozen"}


@pytest.fixture(autouse=True)
async def _empty_usage(env: _Env) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(text("DELETE FROM lastfm_cache_usage"))


async def _seed(env: _Env, rows: dict[str, tuple[int, datetime]]) -> None:
    async with env.owner_engine.begin() as connection:
        for category, (size, measured_at) in rows.items():
            await connection.execute(
                text(
                    "INSERT INTO lastfm_cache_usage (category, bytes, measured_at) "
                    "VALUES (:c, :b, :m)"
                ),
                {"c": category, "b": size, "m": measured_at},
            )


def _at(minute: int) -> datetime:
    return datetime(2026, 11, 12, 10, minute, 0, tzinfo=timezone.utc)


_FOUR = {
    "graph": (1000, _at(1)),
    "charts": (2000, _at(5)),
    "loved": (300, _at(3)),
    "profile": (40, _at(2)),
}


async def test_admin_sees_aggregates_of_the_four_categories(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")
    await _seed(env, _FOUR)

    response = await client.get(_PATH, headers=admin.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    by_category = {item["category"]: item for item in body["shared"]}
    assert [item["category"] for item in body["shared"]] == ["graph", "charts"]
    assert by_category["graph"]["bytes"] == 1000
    assert by_category["charts"]["bytes"] == 2000
    assert body["private_bytes"] == 340
    assert body["total_bytes"] == 3340
    assert body["measured_at"] == "2026-11-12T10:05:00Z"


async def test_empty_table_gives_null_measured_at_and_zeros(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")

    response = await client.get(_PATH, headers=admin.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["measured_at"] is None
    assert body["total_bytes"] == 0
    assert body["private_bytes"] == 0
    assert [item["bytes"] for item in body["shared"]] == [0, 0]


async def test_listener_gets_403(env: _Env, client: httpx.AsyncClient) -> None:
    listener = await _account(env, "listener")
    await _seed(env, _FOUR)

    response = await client.get(_PATH, headers=listener.headers)

    assert response.status_code == 403, response.text


async def test_body_is_closed_and_never_names_private_categories(
    env: _Env, client: httpx.AsyncClient
) -> None:
    admin = await _account(env, "admin")
    await _seed(env, _FOUR)

    response = await client.get(_PATH, headers=admin.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == _BODY_KEYS
    for item in body["shared"]:
        assert set(item) == _SHARED_KEYS
    assert "loved" not in response.text
    assert "profile" not in response.text


async def test_migration_0069_grant_is_what_lets_the_app_read_measured_at(
    env: _Env, client: httpx.AsyncClient
) -> None:
    """Sin `SELECT (measured_at)` para `melora_app` la ruta da 503; con el, 200."""
    admin = await _account(env, "admin")
    await _seed(env, _FOUR)
    app_role = env.settings.db_app.user
    assert (await client.get(_PATH, headers=admin.headers)).status_code == 200
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(f'REVOKE SELECT (measured_at) ON lastfm_cache_usage FROM "{app_role}"'))
    try:
        revoked = await client.get(_PATH, headers=admin.headers)
    finally:
        async with env.owner_engine.begin() as connection:
            await connection.execute(text(f'GRANT SELECT (measured_at) ON lastfm_cache_usage TO "{app_role}"'))

    assert revoked.status_code == 503, revoked.text
    assert (await client.get(_PATH, headers=admin.headers)).status_code == 200
