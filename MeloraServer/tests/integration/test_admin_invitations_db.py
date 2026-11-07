"""Crear, listar y revocar invitaciones por la app HTTP real contra `melora_ci` (M24a-3 S3).

Cubre lo que los unitarios (motor doble) no ven: el INSERT y el `UPDATE ... RETURNING` reales, los CHECK de
`0062`, el JOIN con `app_user` y la auditoria en la misma transaccion. Reutiliza el entorno de
`test_me_password_end_to_end.py`; las cuentas se crean por SQL del dueno.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import text

from melora.identity.redeem_code import code_hash, normalize_code
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    _fetch,
    client,
    env,
)

_PATH = "/api/v1/admin/invitations"
_CLIENT_BASE = "http://localhost:8080"


async def _create(client: httpx.AsyncClient, who: _Account, role: str = "listener", days: int = 7) -> httpx.Response:
    return await client.post(
        _PATH,
        headers=who.headers,
        json={"role": role, "expires_in_days": days, "client_base_url": _CLIENT_BASE},
    )


async def _row(env: _Env, invitation_id: str) -> dict[str, Any]:
    rows = await _fetch(env, "SELECT * FROM invitation WHERE id = :id", {"id": uuid.UUID(invitation_id)})
    assert len(rows) == 1
    return rows[0]


async def _audit(env: _Env, action: str, invitation_id: str) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT * FROM audit_event WHERE action = :action AND resource_id = :id",
        {"action": action, "id": invitation_id},
    )


async def _seed(env: _Env, creator: _Account, *, created_at: datetime, expires_at: datetime, uses: int = 0) -> uuid.UUID:
    invitation_id = uuid.uuid4()
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO invitation (id, code_hash, offered_role, created_by_user_id, created_at, expires_at, "
                "max_uses, uses, link_base_url) VALUES (:id, :hash, 'listener', :creator, :created, :expires, 1, "
                ":uses, :base)"
            ),
            {
                "id": invitation_id,
                "hash": hashlib.sha256(invitation_id.bytes).digest(),
                "creator": creator.user_id,
                "created": created_at,
                "expires": expires_at,
                "uses": uses,
                "base": _CLIENT_BASE,
            },
        )
    return invitation_id


async def _listed_ids(client: httpx.AsyncClient, who: _Account) -> list[str]:
    response = await client.get(_PATH, headers=who.headers)
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["invitations"]]


async def test_create_inserts_row_and_audit_without_leaking_the_code(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    before = datetime.now(timezone.utc)

    response = await _create(client, owner, days=7)

    assert response.status_code == 201, response.text
    body = response.json()
    row = await _row(env, body["id"])
    assert bytes(row["code_hash"]) == code_hash(normalize_code(body["code"]))
    assert (row["max_uses"], row["uses"], row["offered_role"]) == (1, 0, "listener")
    assert row["created_by_user_id"] == owner.user_id
    # `MELORA_PUBLIC_URL` (si existe en el entorno) gana a la base del cliente: la fila guarda la que uso el enlace.
    assert body["link"].startswith(row["link_base_url"] + "/invite/")
    assert row["link_base_url"] == (_CLIENT_BASE if not body["link_uses_public_url"] else row["link_base_url"])
    assert row["revoked_at"] is None
    assert abs(row["expires_at"] - (before + timedelta(days=7))) < timedelta(minutes=2)

    audit = await _audit(env, "invitations.create", body["id"])
    assert len(audit) == 1
    assert audit[0]["resource_type"] == "invite"
    dump = json.dumps(audit[0], default=str).lower()
    plain = body["code"].lower()
    assert plain not in dump
    assert plain.replace("-", "") not in dump
    assert body["link"].lower() not in dump
    assert "/invite/" not in dump


async def test_revoke_sets_revoked_at_audits_manual_and_second_revoke_is_404(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    created = (await _create(client, owner)).json()

    first = await client.delete(f"{_PATH}/{created['id']}", headers=owner.headers)
    second = await client.delete(f"{_PATH}/{created['id']}", headers=owner.headers)

    assert first.status_code == 204
    assert second.status_code == 404
    assert (await _row(env, created["id"]))["revoked_at"] is not None
    audit = await _audit(env, "invitations.revoke", created["id"])
    assert len(audit) == 1
    assert audit[0]["resource_type"] == "invite"
    assert audit[0]["change_summary"] == {"role": "listener", "cause": "manual"}


async def test_admin_cannot_revoke_anothers_invitation_but_owner_can(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    admin = await _account(env, "admin")
    owners = (await _create(client, owner)).json()

    denied = await client.delete(f"{_PATH}/{owners['id']}", headers=admin.headers)

    assert denied.status_code == 404
    assert (await _row(env, owners["id"]))["revoked_at"] is None
    assert await _audit(env, "invitations.revoke", owners["id"]) == []

    admins = (await _create(client, admin)).json()
    allowed = await client.delete(f"{_PATH}/{admins['id']}", headers=owner.headers)
    assert allowed.status_code == 204
    assert (await _row(env, admins["id"]))["revoked_at"] is not None


async def test_list_shows_only_pending_ordered_newest_first_with_creator_name(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    admin = await _account(env, "admin")
    now = datetime.now(timezone.utc)
    old = (await _create(client, owner)).json()["id"]
    newer = (await _create(client, admin)).json()["id"]
    revoked = (await _create(client, owner)).json()["id"]
    assert (await client.delete(f"{_PATH}/{revoked}", headers=owner.headers)).status_code == 204
    expired = await _seed(env, owner, created_at=now - timedelta(days=2), expires_at=now - timedelta(days=1))
    used = await _seed(env, owner, created_at=now - timedelta(hours=1), expires_at=now + timedelta(days=1), uses=1)

    owner_ids = await _listed_ids(client, owner)

    assert owner_ids == [newer, old]
    assert str(expired) not in owner_ids and str(used) not in owner_ids and revoked not in owner_ids

    response = await client.get(_PATH, headers=owner.headers)
    names = {item["id"]: item["created_by"] for item in response.json()["invitations"]}
    expected = await _fetch(env, "SELECT id, display_name FROM app_user WHERE id = :id", {"id": admin.user_id})
    assert names[newer] == {"user_id": str(admin.user_id), "display_name": expected[0]["display_name"]}

    assert await _listed_ids(client, admin) == [newer]
