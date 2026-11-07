"""`PATCH /api/v1/me/email` y `PATCH /api/v1/me/profile` por la app HTTP real contra `melora_ci` (M24a-1b I1, parte 1).

Cubre lo que los unitarios (motor doble) no pueden ver: la migracion 0058 (varios `email NULL` conviven), el
indice unico `ux_app_user_email` sobre `lower(email)` que decide el 409, que ninguna CHECK de `audit_event`
rechaza las acciones nuevas, y que el `UPDATE` + `reauth_at` + auditoria ocurren en una sola transaccion real.

Reutiliza el entorno de `test_me_password_end_to_end.py` (diario desviado a `tmp_path`, tablas vaciadas).
Cada test crea su propia app, asi que los limitadores (5/min por cuenta y por IP en el email, 10/min en el
perfil) empiezan a cero; ningun test supera esos topes.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _INSERT_USER_SQL,
    _OLD_HASH,
    _OLD_PASSWORD,
    _WRONG_PASSWORD,
    _Account,
    _Env,
    _fetch,
    _insert_session,
    client,
    env,
)

_EMAIL_PATH = "/api/v1/me/email"
_PROFILE_PATH = "/api/v1/me/profile"
_BOOTSTRAP_PATH = "/api/v1/me/bootstrap"
_USERNAME_PREFIX = "m24i1-"
_FAMILY_EMOJI = "\U0001F468‍\U0001F469‍\U0001F467"


async def _user(env: _Env, *, email: str | None) -> _Account:
    user_id = uuid.uuid4()
    username = f"{_USERNAME_PREFIX}{user_id.hex[:12]}"
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            _INSERT_USER_SQL,
            {
                "id": user_id,
                "username": username,
                "email": email,
                "password_hash": _OLD_HASH,
                "role": "listener",
            },
        )
    session_id, token, _ = await _insert_session(env, user_id, with_refresh=False)
    return _Account(user_id, username, session_id, token)


async def _user_row(env: _Env, user_id: uuid.UUID) -> dict[str, Any]:
    return (
        await _fetch(
            env,
            "SELECT email, display_name, updated_at FROM app_user WHERE id = :id",
            {"id": user_id},
        )
    )[0]


async def _session(env: _Env, session_id: uuid.UUID) -> dict[str, Any]:
    return (
        await _fetch(
            env,
            "SELECT revoked_at, reauth_at FROM session WHERE id = :id",
            {"id": session_id},
        )
    )[0]


async def _audit_rows(env: _Env, action: str) -> list[dict[str, Any]]:
    # `doc` es la fila entera como texto (sin los nombres visibles, que son del actor y no del cambio).
    return await _fetch(
        env,
        "SELECT change_summary, actor_user_id, actor_display_name, "
        "(to_jsonb(a) - 'actor_display_name' - 'target_display_name')::text AS doc "
        "FROM audit_event a WHERE action = :action",
        {"action": action},
    )


async def _journal_count(env: _Env) -> int:
    return int((await _fetch(env, "SELECT count(*) AS n FROM security_journal_entry", {}))[0]["n"])


async def _patch_email(client, who: _Account, password: str, email: str | None):
    return await client.patch(
        _EMAIL_PATH, headers=who.headers, json={"current_password": password, "email": email}
    )


async def test_migration_0058_several_accounts_without_email_coexist(env: _Env) -> None:
    accounts = [await _user(env, email=None) for _ in range(3)]

    rows = await _fetch(
        env,
        "SELECT count(*) AS n FROM app_user WHERE id = ANY(:ids) AND email IS NULL",
        {"ids": [a.user_id for a in accounts]},
    )
    assert rows[0]["n"] == 3
    nullable = await _fetch(
        env,
        "SELECT is_nullable FROM information_schema.columns "
        "WHERE table_name = 'app_user' AND column_name = 'email'",
        {},
    )
    assert nullable[0]["is_nullable"] == "YES"
    # 0059 (avatar) tambien esta aplicada: la tabla existe.
    avatar = await _fetch(env, "SELECT to_regclass('user_avatar')::text AS name", {})
    assert avatar[0]["name"] == "user_avatar"
    version = await _fetch(env, "SELECT version_num FROM alembic_version", {})
    assert version[0]["version_num"].startswith("0059")


async def test_email_duplicate_differing_only_in_case_is_409(env: _Env, client) -> None:
    holder = await _user(env, email=f"holder-{uuid.uuid4().hex[:8]}@example.test")
    other = await _user(env, email=f"other-{uuid.uuid4().hex[:8]}@example.test")
    before = await _user_row(env, other.user_id)
    stored = (await _user_row(env, holder.user_id))["email"]

    response = await _patch_email(client, other, _OLD_PASSWORD, stored.upper())

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "users.email_taken"
    assert (await _user_row(env, other.user_id))["email"] == before["email"]
    assert (await _user_row(env, holder.user_id))["email"] == stored
    assert await _audit_rows(env, "users.email.changed") == []
    assert (await _session(env, other.session_id))["reauth_at"] is None  # la transaccion se deshizo entera
    # La sesion sigue viva tras el 409.
    assert (await client.get(_BOOTSTRAP_PATH, headers=other.headers)).status_code == 200


async def test_wrong_current_password_is_403_and_changes_nothing(env: _Env, client) -> None:
    me = await _user(env, email=f"me-{uuid.uuid4().hex[:8]}@example.test")
    before = await _user_row(env, me.user_id)

    response = await _patch_email(client, me, _WRONG_PASSWORD, "brand.new@example.test")

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "auth.invalid_current_password"
    assert await _user_row(env, me.user_id) == before
    assert (await _session(env, me.session_id))["reauth_at"] is None
    assert await _audit_rows(env, "users.email.changed") == []
    assert (await client.get(_BOOTSTRAP_PATH, headers=me.headers)).status_code == 200


async def test_email_success_trims_stamps_reauth_keeps_sessions_and_audits_without_value(
    env: _Env, client
) -> None:
    me = await _user(env, email=None)
    second_session, second_token, _ = await _insert_session(env, me.user_id, with_refresh=True)
    journal_before = await _journal_count(env)
    new_email = f"Trim.Me-{uuid.uuid4().hex[:8]}@Example.test"

    response = await _patch_email(client, me, _OLD_PASSWORD, f"  {new_email}  ")

    assert response.status_code == 204, response.text
    assert (await _user_row(env, me.user_id))["email"] == new_email  # recortado, mayusculas conservadas
    current = await _session(env, me.session_id)
    assert current["reauth_at"] is not None and current["revoked_at"] is None
    other = await _session(env, second_session)
    assert other["revoked_at"] is None
    ok = await client.get(_BOOTSTRAP_PATH, headers={"Authorization": f"Bearer {second_token}"})
    assert ok.status_code == 200
    assert ok.json()["user"]["email"] == new_email

    rows = await _audit_rows(env, "users.email.changed")
    assert len(rows) == 1
    assert rows[0]["change_summary"] == {"field": "email", "changed": True}
    assert rows[0]["actor_user_id"] == me.user_id
    assert new_email.lower() not in rows[0]["doc"].lower()
    assert await _journal_count(env) == journal_before  # un correo no es una credencial: sin linea de diario


async def test_null_and_empty_string_clear_the_email(env: _Env, client) -> None:
    me = await _user(env, email=f"clear-{uuid.uuid4().hex[:8]}@example.test")

    first = await _patch_email(client, me, _OLD_PASSWORD, "")
    assert first.status_code == 204, first.text
    assert (await _user_row(env, me.user_id))["email"] is None
    assert (await client.get(_BOOTSTRAP_PATH, headers=me.headers)).json()["user"]["email"] is None

    refill = await _patch_email(client, me, _OLD_PASSWORD, f"again-{uuid.uuid4().hex[:8]}@example.test")
    assert refill.status_code == 204, refill.text
    assert (await _user_row(env, me.user_id))["email"] is not None

    second = await _patch_email(client, me, _OLD_PASSWORD, None)
    assert second.status_code == 204, second.text
    assert (await _user_row(env, me.user_id))["email"] is None
    assert (await client.get(_BOOTSTRAP_PATH, headers=me.headers)).json()["user"]["email"] is None


async def test_profile_success_trims_and_audits_without_value(env: _Env, client) -> None:
    me = await _user(env, email=None)
    name = f"Nombre {uuid.uuid4().hex[:8]}"

    response = await client.patch(_PROFILE_PATH, headers=me.headers, json={"display_name": f"  {name}  "})

    assert response.status_code == 204, response.text
    assert (await _user_row(env, me.user_id))["display_name"] == name
    rows = await _audit_rows(env, "users.profile.changed")
    assert len(rows) == 1
    assert name not in rows[0]["doc"]
    assert (await client.get(_BOOTSTRAP_PATH, headers=me.headers)).json()["user"]["display_name"] == name


async def test_profile_null_falls_back_to_username(env: _Env, client) -> None:
    me = await _user(env, email=None)
    renamed = await client.patch(_PROFILE_PATH, headers=me.headers, json={"display_name": "Otro nombre"})
    assert renamed.status_code == 204, renamed.text

    response = await client.patch(_PROFILE_PATH, headers=me.headers, json={"display_name": None})

    assert response.status_code == 204, response.text
    assert (await _user_row(env, me.user_id))["display_name"] == me.username  # columna NOT NULL


async def test_profile_unchanged_value_is_204_without_audit_or_updated_at_bump(env: _Env, client) -> None:
    me = await _user(env, email=None)
    first = await client.patch(_PROFILE_PATH, headers=me.headers, json={"display_name": "Estable"})
    assert first.status_code == 204, first.text
    stamped = await _user_row(env, me.user_id)
    assert len(await _audit_rows(env, "users.profile.changed")) == 1

    again = await client.patch(_PROFILE_PATH, headers=me.headers, json={"display_name": " Estable "})

    assert again.status_code == 204, again.text
    assert (await _user_row(env, me.user_id))["updated_at"] == stamped["updated_at"]
    assert len(await _audit_rows(env, "users.profile.changed")) == 1


async def test_profile_composed_emoji_round_trips_through_bootstrap(env: _Env, client) -> None:
    me = await _user(env, email=None)
    name = f"Familia {_FAMILY_EMOJI}"

    response = await client.patch(_PROFILE_PATH, headers=me.headers, json={"display_name": name})

    assert response.status_code == 204, response.text
    assert (await client.get(_BOOTSTRAP_PATH, headers=me.headers)).json()["user"]["display_name"] == name


@pytest.mark.parametrize("escaped", [r"\ud800", r"ab\udc00"])
async def test_profile_lone_surrogate_in_raw_json_is_400_not_500(env: _Env, client, escaped: str) -> None:
    me = await _user(env, email=None)
    before = await _user_row(env, me.user_id)
    # httpx no codifica un sustituto suelto: se manda el JSON ya escapado, como un cliente hostil.
    raw = ('{"display_name": "' + escaped + '"}').encode("ascii")

    response = await client.patch(
        _PROFILE_PATH, headers={**me.headers, "content-type": "application/json"}, content=raw
    )

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "users.display_name_invalid"
    assert await _user_row(env, me.user_id) == before
    assert await _audit_rows(env, "users.profile.changed") == []


async def test_both_new_audit_actions_are_accepted_by_the_real_database(env: _Env, client) -> None:
    me = await _user(env, email=None)

    email = await _patch_email(client, me, _OLD_PASSWORD, f"audit-{uuid.uuid4().hex[:8]}@example.test")
    profile = await client.patch(_PROFILE_PATH, headers=me.headers, json={"display_name": "Auditado"})

    assert email.status_code == 204, email.text
    assert profile.status_code == 204, profile.text
    assert len(await _audit_rows(env, "users.email.changed")) == 1
    assert len(await _audit_rows(env, "users.profile.changed")) == 1
