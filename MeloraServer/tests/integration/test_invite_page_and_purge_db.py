"""Pagina `/invite/{code}`, rutas publicas sin sesion y purga del worker contra `melora_ci` (M24a-3 I-d).

Lo que los unitarios (motor doble) no ven: que `create_app` real deja pasar sin sesion las tres rutas publicas, que
la pagina no escribe nada, y que el `DELETE` de la purga funciona con el grant `SELECT, DELETE` del rol worker.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.identity.redeem_code import CODE_LENGTH, format_code, generate_code
from melora.worker.invitation_purge import purge_old_terminal_invitations
from tests.integration.test_admin_invitations_db import _create, _fetch, _row  # noqa: F401
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Env,
    _account,
    client,
    env,
)


async def test_public_routes_answer_without_a_session(client: httpx.AsyncClient) -> None:
    invented = format_code(generate_code())
    assert len(invented.replace("-", "")) == CODE_LENGTH

    page = await client.get(f"/invite/{invented}")
    preview = await client.post("/api/v1/invitations/preview", json={"code": invented})
    register = await client.post(
        "/api/v1/auth/register", json={"code": invented, "username": "nobody_x1", "password": "Correct-horse-battery-9"}
    )

    assert page.status_code == 200, page.text
    assert preview.status_code == 200, preview.text
    assert preview.json()["valid"] is False
    assert register.status_code == 400, register.text
    assert register.json()["code"] == "auth.invitation_invalid"


async def _counts(env: _Env, invitation_id: str) -> tuple[dict, int]:
    row = await _row(env, invitation_id)
    audit = await _fetch(env, "SELECT count(*) AS n FROM audit_event", {})
    return (
        {key: row[key] for key in ("uses", "failed_attempts", "revoked_at")},
        audit[0]["n"],
    )


async def test_invite_page_has_exact_headers_and_writes_nothing(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    created = (await _create(client, owner)).json()
    before = await _counts(env, created["id"])

    page = await client.get(f"/invite/{created['code']}")

    assert page.status_code == 200, page.text
    assert format_code(created["code"].replace("-", "")) in page.text
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["x-content-type-options"] == "nosniff"
    policy = page.headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert "frame-ancestors 'none'" in policy
    assert "script-src" not in policy
    assert await _counts(env, created["id"]) == before


async def _seed_purge_row(
    env: _Env,
    creator_id: uuid.UUID,
    *,
    created_at: datetime,
    expires_at: datetime,
    revoked_at: datetime | None = None,
    redeemed_at: datetime | None = None,
) -> uuid.UUID:
    invitation_id = uuid.uuid4()
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO invitation (id, code_hash, offered_role, created_by_user_id, created_at, expires_at, "
                "max_uses, uses, revoked_at, redeemed_at, link_base_url) VALUES (:id, :hash, 'listener', :creator, "
                ":created, :expires, 1, :uses, :revoked, :redeemed, 'http://localhost:8080')"
            ),
            {
                "id": invitation_id,
                "hash": uuid.uuid4().bytes * 2,
                "creator": creator_id,
                "created": created_at,
                "expires": expires_at,
                "uses": 1 if redeemed_at else 0,
                "revoked": revoked_at,
                "redeemed": redeemed_at,
            },
        )
    return invitation_id


async def test_purge_with_worker_role_deletes_exactly_the_old_terminal_ones(env: _Env) -> None:
    creator = await _account(env, "owner")
    now = datetime.now(timezone.utc)
    future = now + timedelta(days=10)
    long_ago = now - timedelta(days=60)
    pending = await _seed_purge_row(env, creator.user_id, created_at=now, expires_at=future)
    revoked_old = await _seed_purge_row(
        env, creator.user_id, created_at=long_ago, expires_at=future, revoked_at=now - timedelta(days=31)
    )
    revoked_recent = await _seed_purge_row(
        env, creator.user_id, created_at=long_ago, expires_at=future, revoked_at=now - timedelta(days=5)
    )
    used_old = await _seed_purge_row(
        env, creator.user_id, created_at=long_ago, expires_at=future, redeemed_at=now - timedelta(days=31)
    )
    expired_old = await _seed_purge_row(
        env, creator.user_id, created_at=long_ago, expires_at=now - timedelta(days=31)
    )

    worker_engine = create_async_engine(env.settings.worker_database_url, poolclass=NullPool)
    try:
        deleted = await purge_old_terminal_invitations(worker_engine)
    finally:
        await worker_engine.dispose()

    remaining = {
        row["id"]
        for row in await _fetch(
            env,
            "SELECT id FROM invitation WHERE id = ANY(:ids)",
            {"ids": [pending, revoked_old, revoked_recent, used_old, expired_old]},
        )
    }
    assert deleted == 3
    assert remaining == {pending, revoked_recent}
