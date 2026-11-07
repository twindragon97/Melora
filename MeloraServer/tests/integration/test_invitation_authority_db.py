"""A4/N4 y revocacion por perdida de autoridad del emisor, contra `melora_ci` (M24a-3 I-b).

S8a revoca las invitaciones pendientes cuando el emisor se desactiva o deja de ser Admin; A4 revalida al
previsualizar y al canjear, de modo que un emisor sin autoridad invalida su invitacion aunque nadie la revocara.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import text

from tests.integration.test_admin_invitations_db import _PATH, _audit, _create, _row
from tests.integration.test_admin_users_db import _post, _put_role
from tests.integration.test_auth_register_db import _new_username, _register
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    _fetch,
    client,
    env,
)

_PREVIEW_PATH = "/api/v1/invitations/preview"
_LOST_AUTHORITY = {"role": "listener", "cause": "issuer_lost_authority"}


async def _preview(client: httpx.AsyncClient, code: str) -> dict[str, Any]:
    response = await client.post(_PREVIEW_PATH, json={"code": code})
    assert response.status_code == 200, response.text
    return response.json()


async def _issue(client: httpx.AsyncClient, who: _Account) -> tuple[str, str]:
    response = await _create(client, who)
    assert response.status_code == 201, response.text
    body = response.json()
    return body["id"], body["code"]


async def _sql(env: _Env, statement: str, params: dict[str, Any]) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(statement), params)


async def _authority_audits(env: _Env, invitation_id: str) -> list[dict[str, Any]]:
    return [row for row in await _audit(env, "invitations.revoke", invitation_id) if row["change_summary"] == _LOST_AUTHORITY]


async def _assert_dead(client: httpx.AsyncClient, code: str) -> None:
    assert await _preview(client, code) == {"valid": False, "reason": "revoked"}
    response = await _register(client, code, _new_username())
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "auth.invitation_invalid"


async def _assert_authority_revoked(env: _Env, owner: _Account, ids: list[str]) -> None:
    for invitation_id in ids:
        assert (await _row(env, invitation_id))["revoked_at"] is not None
        audits = await _authority_audits(env, invitation_id)
        assert len(audits) == 1
        assert audits[0]["actor_user_id"] == owner.user_id


async def test_disabling_the_issuer_revokes_pending_and_keeps_the_manual_revocation(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    admin = await _account(env, "admin")
    first_id, first_code = await _issue(client, admin)
    second_id, second_code = await _issue(client, admin)
    manual_id, manual_code = await _issue(client, admin)
    assert (await client.delete(f"{_PATH}/{manual_id}", headers=admin.headers)).status_code == 204
    manual_revoked_at = (await _row(env, manual_id))["revoked_at"]

    assert (await _post(client, owner, admin.user_id, "disable")).status_code == 204

    await _assert_authority_revoked(env, owner, [first_id, second_id])
    assert (await _row(env, manual_id))["revoked_at"] == manual_revoked_at
    assert await _authority_audits(env, manual_id) == []
    rows = await _fetch(
        env, "SELECT count(*) AS n FROM audit_event WHERE action = 'invitations.revoke' AND change_summary->>'cause' = 'issuer_lost_authority'", {}
    )
    assert rows[0]["n"] == 2
    for code in (first_code, second_code, manual_code):
        await _assert_dead(client, code)


async def test_demoting_the_issuer_revokes_pending(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    admin = await _account(env, "admin")
    first_id, first_code = await _issue(client, admin)
    second_id, second_code = await _issue(client, admin)

    assert (await _put_role(client, owner, admin.user_id, "listener")).status_code == 204

    await _assert_authority_revoked(env, owner, [first_id, second_id])
    await _assert_dead(client, first_code)
    await _assert_dead(client, second_code)


async def test_promoting_a_listener_revokes_nothing(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    listener = await _account(env, "listener")
    invitation_id, code = await _issue(client, owner)

    assert (await _put_role(client, owner, listener.user_id, "admin")).status_code == 204

    assert (await _row(env, invitation_id))["revoked_at"] is None
    assert await _authority_audits(env, invitation_id) == []
    assert (await _preview(client, code))["valid"] is True


async def test_issuer_disabled_by_sql_is_revoked_for_preview_and_register_and_valid_again_when_reactivated(
    env: _Env, client
) -> None:
    await _account(env, "owner")
    admin = await _account(env, "admin")
    invitation_id, code = await _issue(client, admin)

    await _sql(env, "UPDATE app_user SET status = 'disabled' WHERE id = :id", {"id": admin.user_id})

    assert (await _row(env, invitation_id))["revoked_at"] is None
    assert await _preview(client, code) == {"valid": False, "reason": "revoked"}
    refused = await _register(client, code, _new_username())
    assert (refused.status_code, refused.json()["code"]) == (400, "auth.invitation_invalid")

    await _sql(env, "UPDATE app_user SET status = 'active' WHERE id = :id", {"id": admin.user_id})

    assert (await _preview(client, code))["valid"] is True


async def test_preview_unknown_expired_and_used_codes(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    unknown = await _preview(client, "ABCDEFGHJKMNPQRSTVWXYZ2345")
    assert unknown == {"valid": False}
    assert "reason" not in unknown

    expired_id, expired_code = await _issue(client, owner)
    past = datetime.now(timezone.utc) - timedelta(days=2)
    await _sql(
        env,
        "UPDATE invitation SET created_at = :created, expires_at = :expires WHERE id = :id",
        {"created": past - timedelta(days=1), "expires": past, "id": uuid.UUID(expired_id)},
    )
    assert await _preview(client, expired_code) == {"valid": False, "reason": "expired"}

    used_id, used_code = await _issue(client, owner)
    await _sql(env, "UPDATE invitation SET uses = 1 WHERE id = :id", {"id": uuid.UUID(used_id)})
    assert await _preview(client, used_code) == {"valid": False, "reason": "used"}
