"""`POST /api/v1/admin/users/{id}/owner-transfer` por la app HTTP real contra `melora_ci` (M24a-6 I1b).

El servicio ya tiene su integracion (`test_owner_transfer.py`: orden, concurrencia, resets); aqui va la ruta de
extremo a extremo: reautenticacion con la contrasena del cuerpo, respuestas del contrato, auditoria con el rol
con el que actuo el Owner (`owner`) y la revocacion de sesiones y refresh tokens del nuevo Owner.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _OLD_PASSWORD,
    _WRONG_PASSWORD,
    _Account,
    _Env,
    _account,
    _fetch,
    _session_row,
    client,
    env,
)

_AUTHENTICATED_PATH = "/api/v1/me/bootstrap"
_LOGIN_PATH = "/api/v1/auth/login"
_REFRESH_PATH = "/api/v1/auth/refresh"


def _transfer_path(target_id: uuid.UUID | str) -> str:
    return f"/api/v1/admin/users/{target_id}/owner-transfer"


def _detail_path(target: _Account) -> str:
    return f"/api/v1/admin/users/{target.user_id}"


async def _transfer(client: httpx.AsyncClient, actor: _Account, target_id, password: str = _OLD_PASSWORD):
    return await client.post(_transfer_path(target_id), headers=actor.headers, json={"current_password": password})


async def _login_tokens(client: httpx.AsyncClient, who: _Account) -> dict[str, Any]:
    response = await client.post(
        _LOGIN_PATH, json={"username": who.username, "password": _OLD_PASSWORD, "remember_device": False}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _roles(env: _Env, *accounts: _Account) -> list[str]:
    roles = []
    for account in accounts:
        rows = await _fetch(env, "SELECT role FROM app_user WHERE id = :id", {"id": account.user_id})
        roles.append(rows[0]["role"])
    return roles


async def _audit_rows(env: _Env) -> list[dict[str, Any]]:
    return await _fetch(env, "SELECT actor_role_at_time FROM audit_event WHERE action = 'owner.transfer'", {})


async def _revoked_session_count(env: _Env, user_id: uuid.UUID) -> int:
    rows = await _fetch(
        env, "SELECT count(*) AS n FROM session WHERE user_id = :id AND revoked_at IS NOT NULL", {"id": user_id}
    )
    return int(rows[0]["n"])


async def test_owner_transfers_the_role_end_to_end(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    incoming = await _account(env, "admin")
    assert (await client.get(_AUTHENTICATED_PATH, headers=incoming.headers)).status_code == 200

    response = await _transfer(client, owner, incoming.user_id)

    assert response.status_code == 204, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert await _roles(env, owner, incoming) == ["admin", "owner"]
    assert (await client.get(_AUTHENTICATED_PATH, headers=incoming.headers)).status_code == 401
    assert (await _session_row(env, incoming.session_id))["revoked_at"] is not None
    # El saliente conserva su sesion y ya se ve como admin.
    assert (await client.get(_AUTHENTICATED_PATH, headers=owner.headers)).status_code == 200
    assert (await _session_row(env, owner.session_id))["revoked_at"] is None
    detail = await client.get(_detail_path(owner), headers=owner.headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["role"] == "admin"
    # Auditoria: el rol con el que actuo, no el que tiene tras el traspaso.
    assert [row["actor_role_at_time"] for row in await _audit_rows(env)] == ["owner"]


async def test_wrong_password_is_403_and_changes_nothing(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    incoming = await _account(env, "admin")

    response = await _transfer(client, owner, incoming.user_id, _WRONG_PASSWORD)

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "auth.invalid_current_password"
    assert await _roles(env, owner, incoming) == ["owner", "admin"]
    assert await _revoked_session_count(env, incoming.user_id) == 0
    assert await _audit_rows(env) == []
    assert (await client.get(_AUTHENTICATED_PATH, headers=owner.headers)).status_code == 200
    assert (await client.get(_AUTHENTICATED_PATH, headers=incoming.headers)).status_code == 200


async def test_admin_cannot_transfer_and_password_is_not_checked(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    admin = await _account(env, "admin")

    # Contrasena deliberadamente errónea: si se verificara antes del permiso, seria invalid_current_password.
    response = await _transfer(client, admin, owner.user_id, _WRONG_PASSWORD)

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "auth.permission_denied"
    assert await _roles(env, owner, admin) == ["owner", "admin"]
    assert await _audit_rows(env) == []


async def test_target_that_is_not_an_active_admin_is_409(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    listener = await _account(env, "listener")

    response = await _transfer(client, owner, listener.user_id)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "users.target_not_active_admin"
    assert await _roles(env, owner, listener) == ["owner", "listener"]
    assert await _audit_rows(env) == []


async def test_target_that_is_oneself_is_409(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")

    response = await _transfer(client, owner, owner.user_id)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "users.target_is_self"
    assert await _roles(env, owner) == ["owner"]


async def test_unknown_target_is_404(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")

    response = await _transfer(client, owner, uuid.uuid4())

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "users.not_found"
    assert await _roles(env, owner) == ["owner"]


async def test_incoming_owner_refresh_token_stops_working(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    incoming = await _account(env, "admin")
    tokens = await _login_tokens(client, incoming)
    refresh_token = tokens["refresh_token"]

    response = await _transfer(client, owner, incoming.user_id)

    assert response.status_code == 204, response.text
    rows = await _fetch(
        env,
        "SELECT r.status, r.revoke_reason FROM refresh_token r JOIN session s ON s.id = r.session_id "
        "WHERE s.user_id = :id",
        {"id": incoming.user_id},
    )
    assert rows and all(row["status"] == "revoked" for row in rows)
    refreshed = await client.post(_REFRESH_PATH, json={"refresh_token": refresh_token})
    assert refreshed.status_code == 401, refreshed.text
