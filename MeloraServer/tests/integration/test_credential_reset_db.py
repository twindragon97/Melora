"""Reset de credencial emitido por un admin, de extremo a extremo contra `melora_ci` (M24a-4 I1).

Emision (`POST /admin/users/{id}/credential-reset`) y canje (`POST /auth/credential-reset/redeem`) por la app real:
sesiones y familias de refresh revocadas con el CHECK real, auditoria, linea `credential_changed` con
`via=admin_reset` en el fichero del diario, A3 (revalidacion bajo bloqueo), revocacion al cambiar el acceso (S5a),
"solo vale el ultimo" y purga con el rol worker.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.security_journal.writer import journal_path
from melora.worker.invitation_purge import purge_old_terminal_invitations
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _NEW_PASSWORD,
    _OLD_PASSWORD,
    _Account,
    _Env,
    _account,
    _fetch,
    _insert_session,
    _login,
    _refresh_row,
    _session_row,
    client,
    env,
)

_CLIENT_BASE = "http://localhost:8080"
_REDEEM_PATH = "/api/v1/auth/credential-reset/redeem"
_GENERIC_CODE = "auth.reset_invalid"
_FRESH_PASSWORD = "yet-another-passphrase-77"


async def _reauth(env: _Env, who: _Account) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE session SET reauth_at = now() WHERE id = :id"), {"id": who.session_id}
        )


async def _issue(client: httpx.AsyncClient, env: _Env, issuer: _Account, target: _Account) -> dict[str, Any]:
    await _reauth(env, issuer)
    response = await client.post(
        f"/api/v1/admin/users/{target.user_id}/credential-reset",
        headers=issuer.headers,
        json={"client_base_url": _CLIENT_BASE},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _redeem(client: httpx.AsyncClient, code: str, password: str = _NEW_PASSWORD) -> httpx.Response:
    return await client.post(_REDEEM_PATH, json={"code": code, "new_password": password})


async def _reset_rows(env: _Env, target: _Account) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT id, used_at, revoked_at FROM credential_reset WHERE user_id = :id ORDER BY created_at",
        {"id": target.user_id},
    )


async def _audit(env: _Env, action: str) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT target_user_id, actor_kind, change_summary FROM audit_event WHERE action = :action",
        {"action": action},
    )


def _journal_lines(env: _Env) -> list[dict[str, Any]]:
    raw = journal_path(env.journal_directory).read_bytes().decode("utf-8")
    return [json.loads(line) for line in raw.split("\n") if line]


async def _assert_generic_failure(client: httpx.AsyncClient, env: _Env, code: str, target: _Account) -> None:
    response = await _redeem(client, code)
    assert response.status_code == 400, response.text
    assert response.json()["code"] == _GENERIC_CODE
    assert await _login(client, target.username, _OLD_PASSWORD) == 200
    assert await _login(client, target.username, _NEW_PASSWORD) == 401


async def test_issue_and_redeem_end_to_end(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    target = await _account(env, "listener")
    _, _, refresh_two = await _insert_session(env, target.user_id, with_refresh=True)
    assert refresh_two is not None
    # `_account` crea una sesion sin refresh; la segunda lleva familia.
    bystander = await _account(env, "listener")
    bystander_session = bystander.session_id

    issued = await _issue(client, env, owner, target)
    assert issued["code"] and issued["link"] and issued["expires_at"]
    assert len(await _audit(env, "users.credential_reset.issued")) == 1

    response = await _redeem(client, issued["code"])

    assert response.status_code == 204, response.text
    rows = await _reset_rows(env, target)
    assert len(rows) == 1 and rows[0]["used_at"] is not None and rows[0]["revoked_at"] is None
    for session_id in (target.session_id,):
        row = await _session_row(env, session_id)
        assert row["revoked_at"] is not None and row["revoke_reason"] == "password_changed"
    sessions = await _fetch(
        env,
        "SELECT revoked_at, revoke_reason FROM session WHERE user_id = :id",
        {"id": target.user_id},
    )
    assert len(sessions) == 2
    assert all(row["revoked_at"] is not None and row["revoke_reason"] == "password_changed" for row in sessions)
    family = await _refresh_row(env, refresh_two)
    assert family["status"] == "revoked" and family["revoke_reason"] == "password_changed"
    assert (await _session_row(env, bystander_session))["revoked_at"] is None

    assert await _login(client, target.username, _OLD_PASSWORD) == 401
    assert await _login(client, target.username, _NEW_PASSWORD) == 200

    redeemed = await _audit(env, "users.credential_reset.redeemed")
    assert len(redeemed) == 1 and redeemed[0]["target_user_id"] == target.user_id
    credential_lines = [line for line in _journal_lines(env) if line["kind"] == "credential_changed"]
    assert len(credential_lines) == 1
    assert credential_lines[0]["payload"] == {"via": "admin_reset"}


async def test_second_use_of_the_code_is_generic(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    target = await _account(env, "listener")
    issued = await _issue(client, env, owner, target)
    assert (await _redeem(client, issued["code"])).status_code == 204

    again = await _redeem(client, issued["code"], _FRESH_PASSWORD)

    assert again.status_code == 400
    assert again.json()["code"] == _GENERIC_CODE
    assert await _login(client, target.username, _NEW_PASSWORD) == 200


async def test_a3_listener_promoted_to_admin_after_issue_is_generic(env: _Env, client: httpx.AsyncClient) -> None:
    admin = await _account(env, "admin")
    target = await _account(env, "listener")
    issued = await _issue(client, env, admin, target)
    # Cambio directo (no por la API): aisla la revalidacion del canje de la revocacion S5a.
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE app_user SET role = 'admin' WHERE id = :id"), {"id": target.user_id}
        )

    await _assert_generic_failure(client, env, issued["code"], target)


async def test_a3_issuer_demoted_disabled_or_target_disabled_is_generic(
    env: _Env, client: httpx.AsyncClient
) -> None:
    demoted_issuer = await _account(env, "admin")
    disabled_issuer = await _account(env, "admin")
    disabled_target_issuer = await _account(env, "admin")
    targets = [await _account(env, "listener") for _ in range(3)]
    codes = [
        (await _issue(client, env, issuer, target))["code"]
        for issuer, target in zip((demoted_issuer, disabled_issuer, disabled_target_issuer), targets)
    ]
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE app_user SET role = 'listener' WHERE id = :id"), {"id": demoted_issuer.user_id}
        )
        await connection.execute(
            text("UPDATE app_user SET status = 'disabled' WHERE id = :id"), {"id": disabled_issuer.user_id}
        )
        await connection.execute(
            text("UPDATE app_user SET status = 'disabled' WHERE id = :id"), {"id": targets[2].user_id}
        )

    # El objetivo desactivado no puede entrar: se comprueba solo que el canje es generico y no cambia nada.
    await _assert_generic_failure(client, env, codes[0], targets[0])
    await _assert_generic_failure(client, env, codes[1], targets[1])
    response = await _redeem(client, codes[2])
    assert response.status_code == 400 and response.json()["code"] == _GENERIC_CODE
    assert (await _session_row(env, targets[2].session_id))["revoked_at"] is None


async def test_access_change_through_the_api_revokes_pending_resets_with_audit(
    env: _Env, client: httpx.AsyncClient
) -> None:
    owner = await _account(env, "owner")
    issuer = await _account(env, "admin")
    target_disabled = await _account(env, "listener")
    target_demoted_issuer = await _account(env, "listener")
    code_disabled = (await _issue(client, env, owner, target_disabled))["code"]
    code_issuer = (await _issue(client, env, issuer, target_demoted_issuer))["code"]

    disabled = await client.post(f"/api/v1/admin/users/{target_disabled.user_id}/disable", headers=owner.headers)
    demoted = await client.put(
        f"/api/v1/admin/users/{issuer.user_id}/role", headers=owner.headers, json={"role": "listener"}
    )

    assert disabled.status_code == 204, disabled.text
    assert demoted.status_code == 204, demoted.text
    for target in (target_disabled, target_demoted_issuer):
        rows = await _reset_rows(env, target)
        assert len(rows) == 1 and rows[0]["revoked_at"] is not None and rows[0]["used_at"] is None
    revoked = await _audit(env, "users.credential_reset.revoked")
    assert len(revoked) == 2
    assert all(row["change_summary"] == {"cause": "access_changed"} for row in revoked)
    assert {row["target_user_id"] for row in revoked} == {target_disabled.user_id, target_demoted_issuer.user_id}
    for code in (code_disabled, code_issuer):
        response = await _redeem(client, code)
        assert response.status_code == 400 and response.json()["code"] == _GENERIC_CODE


async def test_issuing_twice_only_the_last_code_works(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    target = await _account(env, "listener")
    first = await _issue(client, env, owner, target)
    second = await _issue(client, env, owner, target)

    rows = await _reset_rows(env, target)
    assert len(rows) == 2
    assert rows[0]["revoked_at"] is not None and rows[1]["revoked_at"] is None
    stale = await _redeem(client, first["code"])
    assert stale.status_code == 400 and stale.json()["code"] == _GENERIC_CODE
    assert (await _redeem(client, second["code"])).status_code == 204


async def _seed_reset(
    env: _Env,
    target: _Account,
    issuer: _Account,
    *,
    created_at: datetime,
    used_at: datetime | None = None,
    revoked_at: datetime | None = None,
    expires_at: datetime,
) -> uuid.UUID:
    reset_id = uuid.uuid4()
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO credential_reset (id, user_id, token_hash, created_by_user_id, created_at, expires_at, "
                "used_at, revoked_at, link_base_url) VALUES (:id, :user, :hash, :issuer, :created, :expires, "
                ":used, :revoked, :base)"
            ),
            {
                "id": reset_id,
                "user": target.user_id,
                "hash": uuid.uuid4().bytes * 2,
                "issuer": issuer.user_id,
                "created": created_at,
                "expires": expires_at,
                "used": used_at,
                "revoked": revoked_at,
                "base": _CLIENT_BASE,
            },
        )
    return reset_id


async def test_purge_deletes_old_terminal_resets_and_keeps_live_and_recent_ones(env: _Env) -> None:
    owner = await _account(env, "owner")
    old_target = await _account(env, "listener")
    live_target = await _account(env, "listener")
    recent_target = await _account(env, "listener")
    now = datetime.now(timezone.utc)
    long_ago = now - timedelta(days=60)
    future = now + timedelta(days=1)
    used_old = await _seed_reset(
        env, old_target, owner, created_at=long_ago, used_at=now - timedelta(days=31), expires_at=future
    )
    live = await _seed_reset(env, live_target, owner, created_at=now, expires_at=future)
    used_recent = await _seed_reset(
        env, recent_target, owner, created_at=long_ago, used_at=now - timedelta(days=5), expires_at=future
    )

    worker_engine = create_async_engine(env.settings.worker_database_url, poolclass=NullPool)
    try:
        await purge_old_terminal_invitations(worker_engine)
    finally:
        await worker_engine.dispose()

    remaining = {
        row["id"]
        for row in await _fetch(
            env, "SELECT id FROM credential_reset WHERE id = ANY(:ids)", {"ids": [used_old, live, used_recent]}
        )
    }
    assert remaining == {live, used_recent}
