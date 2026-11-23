"""`app_user.credential_state` (0087) contra `melora_ci`: se lee la COLUMNA con `SELECT` en cada paso.

Las pruebas unitarias afirman el texto del SQL; aqui se comprueba el efecto. Recorrido: una cuenta nace en `ok`,
`melora break-glass` la deja en `must_change`, el login lo devuelve en `user.credential_state`, el cambio propio la
devuelve a `ok`. Aparte: el canje de un restablecimiento tambien limpia, y el rehash de `login.py` NO limpia
(regenera el hash de la misma contrasena, no es un cambio de contrasena). Y la respuesta del login sigue siendo
aditiva: las claves que ya viajaban en `user` conservan su nombre.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text

from melora.identity import owner_break_glass
from melora.identity.owner_break_glass import NewOwnerPassword, OwnerAccount, reset_owner_password
from melora.identity.passwords import Argon2PasswordHasher, PasswordHashingSettings
from tests.integration.test_credential_reset_db import _issue, _redeem
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _LOGIN_PATH,
    _NEW_PASSWORD,
    _OLD_PASSWORD,
    _PASSWORD_PATH,
    _Env,
    _account,
    _fetch,
    client,
    env,
)
from tests.support.subject_digest import TEST_KEYRING

_BREAK_GLASS_PASSWORD = "tendedero-azul-lluvia-4471"
_ROOT_USER_KEYS = {"id", "username", "display_name"}
# Mas flojo que los ajustes de la app (19456 KiB, t=2): `needs_rehash` lo da por desfasado.
_WEAK_HASHER = Argon2PasswordHasher(
    PasswordHashingSettings(memory_kib=8192, time_cost=1, parallelism=1, max_concurrency=4)
)


async def _state(env: _Env, user_id: uuid.UUID) -> str:
    rows = await _fetch(env, "SELECT credential_state FROM app_user WHERE id = :id", {"id": user_id})
    return rows[0]["credential_state"]


async def _hash(env: _Env, user_id: uuid.UUID) -> str:
    rows = await _fetch(env, "SELECT password_hash FROM app_user WHERE id = :id", {"id": user_id})
    return rows[0]["password_hash"]


async def _set_state(env: _Env, user_id: uuid.UUID, state: str) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE app_user SET credential_state = :state WHERE id = :id"),
            {"state": state, "id": user_id},
        )


async def _login_user(client: httpx.AsyncClient, username: str, password: str) -> dict:
    response = await client.post(
        _LOGIN_PATH, json={"username": username, "password": password, "remember_device": False}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_break_glass_then_login_then_own_change_walks_the_column(
    env: _Env, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await _account(env, "owner")
    monkeypatch.setattr(owner_break_glass, "security_journal_directory", lambda: env.journal_directory)
    assert await _state(env, owner.user_id) == "ok"

    await reset_owner_password(
        env.settings,
        OwnerAccount(user_id=owner.user_id, username=owner.username),
        NewOwnerPassword(_BREAK_GLASS_PASSWORD),
        TEST_KEYRING,
    )
    assert await _state(env, owner.user_id) == "must_change"

    body = await _login_user(client, owner.username, _BREAK_GLASS_PASSWORD)
    assert body["user"]["credential_state"] == "must_change"
    assert await _state(env, owner.user_id) == "must_change"  # entrar no lo limpia

    response = await client.post(
        _PASSWORD_PATH,
        headers={"Authorization": f"Bearer {body['access_token']}"},
        json={"current_password": _BREAK_GLASS_PASSWORD, "new_password": _NEW_PASSWORD},
    )
    assert response.status_code == 204, response.text
    assert await _state(env, owner.user_id) == "ok"

    body = await _login_user(client, owner.username, _NEW_PASSWORD)
    assert body["user"]["credential_state"] == "ok"


async def test_own_change_clears_must_change(env: _Env, client: httpx.AsyncClient) -> None:
    me = await _account(env, "listener")
    await _set_state(env, me.user_id, "must_change")
    assert await _state(env, me.user_id) == "must_change"

    response = await client.post(
        _PASSWORD_PATH,
        headers=me.headers,
        json={"current_password": _OLD_PASSWORD, "new_password": _NEW_PASSWORD},
    )

    assert response.status_code == 204, response.text
    assert await _state(env, me.user_id) == "ok"


async def test_redeem_of_a_reset_clears_must_change(env: _Env, client: httpx.AsyncClient) -> None:
    issuer = await _account(env, "owner")
    target = await _account(env, "listener")
    await _set_state(env, target.user_id, "must_change")
    issued = await _issue(client, env, issuer, target)

    response = await _redeem(client, issued["code"])

    assert response.status_code == 204, response.text
    assert await _state(env, target.user_id) == "ok"


async def test_rehash_on_login_does_not_clear_must_change(env: _Env, client: httpx.AsyncClient) -> None:
    me = await _account(env, "listener")
    weak_hash = _WEAK_HASHER.hash_sync(_OLD_PASSWORD)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE app_user SET password_hash = :hash, credential_state = 'must_change' WHERE id = :id"),
            {"hash": weak_hash, "id": me.user_id},
        )

    body = await _login_user(client, me.username, _OLD_PASSWORD)

    # Sin esto la prueba seria vacua: el rehash tiene que haber ocurrido de verdad.
    assert await _hash(env, me.user_id) != weak_hash
    assert body["user"]["credential_state"] == "must_change"
    assert await _state(env, me.user_id) == "must_change"


async def test_login_user_object_keeps_the_keys_it_already_had(env: _Env, client: httpx.AsyncClient) -> None:
    me = await _account(env, "listener")

    body = await _login_user(client, me.username, _OLD_PASSWORD)

    assert _ROOT_USER_KEYS <= set(body["user"])
    assert body["user"]["id"] == str(me.user_id)
    assert body["user"]["username"] == me.username
    assert body["user"]["display_name"] == me.username
    assert body["user"]["credential_state"] == "ok"
    assert {"access_token", "token_type", "expires_in", "refresh_token", "refresh_expires_in", "session_id"} <= set(body)
