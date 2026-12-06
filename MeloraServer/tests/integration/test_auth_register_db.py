"""Registro por invitacion por la app HTTP real contra `melora_ci`.

Cubre lo que los unitarios no ven: el `INSERT INTO app_user` con el rol `melora_app` (columnas NOT NULL y
disparadores definer de 0033/0035), el consumo de la invitacion, el contador de intentos fallidos y la
auditoria en la misma transaccion. Reutiliza el entorno de `test_me_password_end_to_end.py`.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from melora.identity.passwords import Argon2PasswordHasher
from melora.interfaces.http.app import create_app
from tests.integration.test_admin_invitations_db import _audit, _create, _row
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    _fetch,
    client,
    env,
)
from tests.support.subject_digest import TEST_KEYRING

_REGISTER_PATH = "/api/v1/auth/register"
_LOGIN_PATH = "/api/v1/auth/login"
_SESSION_PROBE_PATH = "/api/v1/me/history"
_PASSWORD = "another-long-passphrase-42"
_WEAK_PASSWORD = "short"
_MAX_FAILED_ATTEMPTS = 3


def _new_username() -> str:
    return f"reg-{uuid.uuid4().hex[:10]}"


async def _register(client: httpx.AsyncClient, code: str, username: str, password: str = _PASSWORD) -> httpx.Response:
    return await client.post(
        _REGISTER_PATH,
        json={"code": code, "username": username, "password": password, "remember_device": False},
    )


async def _invitation_code(client: httpx.AsyncClient, who: _Account, role: str = "listener") -> tuple[str, str]:
    response = await _create(client, who, role=role)
    assert response.status_code == 201, response.text
    body = response.json()
    return body["id"], body["code"]


@pytest.fixture
async def limited_client(env: _Env, monkeypatch: pytest.MonkeyPatch):
    """App con tope de intentos fallidos bajo; el entorno se fija antes de `create_app`, que lo lee al construirse."""
    monkeypatch.setenv("MELORA_INVITATION_MAX_FAILED_ATTEMPTS", str(_MAX_FAILED_ATTEMPTS))
    application = create_app(settings=env.settings, keyring=TEST_KEYRING)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application, client=("127.0.0.1", 50000)),
            base_url="http://testserver",
        ) as http_client:
            yield http_client
    finally:
        await application.state.login_service.aclose()


async def _user_by_username(env: _Env, username: str) -> dict[str, Any]:
    rows = await _fetch(env, "SELECT * FROM app_user WHERE username = :u", {"u": username})
    assert len(rows) == 1
    return rows[0]


async def test_register_happy_path_creates_user_triggers_audit_and_session(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    invitation_id, code = await _invitation_code(client, owner)
    username = _new_username()

    response = await _register(client, code, username)

    assert response.status_code == 200, response.text
    body = response.json()
    user = await _user_by_username(env, username)
    assert user["role"] == "listener"
    assert user["subject_digest"] is not None
    assert user["display_name"] == username
    user_id = user["id"]
    # Comparacion exacta a proposito: una clave nueva en el objeto `user` rompe aqui, porque ese cuerpo lo
    # consume el cliente instalado. Al anadir una, se anade tambien aqui -- no se relaja la comparacion.
    # `credential_state` nace en 'ok': una cuenta recien registrada no tiene que cambiar nada.
    assert body["user"] == {
        "id": str(user_id),
        "username": username,
        "display_name": username,
        "credential_state": "ok",
    }

    # Las filas que crean los disparadores AFTER INSERT ON app_user (0033, 0035).
    for table in ("user_download_version", "user_scheduler_state"):
        rows = await _fetch(env, f"SELECT * FROM {table} WHERE user_id = :id", {"id": user_id})
        assert len(rows) == 1, table

    row = await _row(env, invitation_id)
    assert row["uses"] == 1
    assert row["redeemed_by_user_id"] == user_id
    assert row["failed_attempts"] == 0

    audit = await _audit(env, "invitations.redeem", invitation_id)
    assert len(audit) == 1
    assert audit[0]["resource_type"] == "invite"
    dump = json.dumps(audit[0], default=str).lower()
    assert code.lower() not in dump and code.lower().replace("-", "") not in dump
    assert str(user_id) in dump

    probe = await client.get(_SESSION_PROBE_PATH, headers={"Authorization": f"Bearer {body['access_token']}"})
    assert probe.status_code == 200, probe.text

    login = await client.post(_LOGIN_PATH, json={"username": username, "password": _PASSWORD, "remember_device": False})
    assert login.status_code == 200, login.text
    assert set(body) == set(login.json())


async def test_audit_redeem_actor_and_target_are_the_new_user(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    invitation_id, code = await _invitation_code(client, owner)
    username = _new_username()
    assert (await _register(client, code, username)).status_code == 200
    user_id = (await _user_by_username(env, username))["id"]

    audit = (await _audit(env, "invitations.redeem", invitation_id))[0]
    ids = {str(value) for value in audit.values() if isinstance(value, (uuid.UUID, str))}
    ids |= {str(value) for key, value in audit.items() if isinstance(value, dict) for value in value.values()}
    assert str(user_id) in ids
    columns = [key for key, value in audit.items() if value == user_id or str(value) == str(user_id)]
    assert len(columns) >= 2, f"actor y target deben ser el nuevo usuario; columnas con su id: {columns}"


async def test_same_code_twice_is_invitation_invalid(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    _, code = await _invitation_code(client, owner)
    assert (await _register(client, code, _new_username())).status_code == 200

    again = await _register(client, code, _new_username())

    assert again.status_code == 400
    assert again.json()["code"] == "auth.invitation_invalid"


async def test_username_taken_is_409_and_does_not_consume_the_invitation(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    invitation_id, code = await _invitation_code(client, owner)

    response = await _register(client, code, owner.username.upper())

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "auth.username_taken"
    row = await _row(env, invitation_id)
    assert (row["uses"], row["failed_attempts"], row["redeemed_by_user_id"]) == (0, 1, None)
    # La invitacion sigue sirviendo con otro nombre.
    assert (await _register(client, code, _new_username())).status_code == 200


async def test_password_policy_rejection_counts_failure_without_hashing(
    env: _Env, client, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await _account(env, "owner")
    invitation_id, code = await _invitation_code(client, owner)
    calls: list[str] = []
    original = Argon2PasswordHasher.hash

    async def counting_hash(self, password: str) -> str:
        calls.append("hash")
        return await original(self, password)

    monkeypatch.setattr(Argon2PasswordHasher, "hash", counting_hash)

    response = await _register(client, code, _new_username(), _WEAK_PASSWORD)

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "auth.password_policy"
    assert calls == []
    row = await _row(env, invitation_id)
    assert (row["failed_attempts"], row["uses"]) == (1, 0)

    # Contraste: un registro valido si pasa por el hasher (la espia funciona).
    assert (await _register(client, code, _new_username())).status_code == 200
    assert calls == ["hash"]


async def test_failed_attempts_cap_revokes_with_system_audit(env: _Env, limited_client) -> None:
    owner = await _account(env, "owner")
    invitation_id, code = await _invitation_code(limited_client, owner)

    for _ in range(_MAX_FAILED_ATTEMPTS):
        response = await _register(limited_client, code, _new_username(), _WEAK_PASSWORD)
        assert response.status_code == 400
        assert response.json()["code"] == "auth.password_policy"

    row = await _row(env, invitation_id)
    assert row["revoked_at"] is not None
    assert row["failed_attempts"] == _MAX_FAILED_ATTEMPTS
    audit = await _audit(env, "invitations.revoke", invitation_id)
    assert len(audit) == 1
    assert audit[0]["change_summary"] == {"role": "listener", "cause": "failed_attempts"}
    assert "system" in json.dumps(audit[0], default=str).lower()

    fourth = await _register(limited_client, code, _new_username())
    assert fourth.status_code == 400
    assert fourth.json()["code"] == "auth.invitation_invalid"
    assert (await _row(env, invitation_id))["uses"] == 0


async def test_admin_invitation_creates_an_admin(env: _Env, client) -> None:
    owner = await _account(env, "owner")
    invitation_id, code = await _invitation_code(client, owner, role="admin")
    username = _new_username()

    response = await _register(client, code, username)

    assert response.status_code == 200, response.text
    user = await _user_by_username(env, username)
    assert user["role"] == "admin"
    assert (await _row(env, invitation_id))["redeemed_by_user_id"] == user["id"]
