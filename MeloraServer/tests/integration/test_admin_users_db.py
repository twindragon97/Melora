"""Operaciones de administracion de usuarios por la app HTTP real contra `melora_ci` (M24a-2 I1).

Cubre lo que los unitarios (motor doble) no ven: las transacciones N5 reales, la revocacion de sesiones y
familias, los privilegios de columna de la migracion 0061, la clase B1 con el diario no escribible y las
carreras (actor desactivado entre la validacion y el bloqueo; operaciones cruzadas sin interbloqueo).

Reutiliza el entorno de `test_me_password_end_to_end.py` (diario desviado a `tmp_path`, tablas vaciadas).
Un Owner, un Admin y dos Listeners por prueba, con las cuentas creadas directamente por SQL del dueno.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from melora.identity.refresh import build_refresh_token, generate_refresh_secret, hash_refresh_token
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    _fetch,
    _insert_session,
    _refresh_row,
    _session_row,
    client,
    env,
)
from tests.integration.test_security_journal_lock_order import _wait_for_lock_waiter

_USERS_PATH = "/api/v1/admin/users"
_REFRESH_PATH = "/api/v1/auth/refresh"
_BOOTSTRAP_PATH = "/api/v1/me/bootstrap"
_DOWNLOADS_REQUEST = "downloads.request"
_WAIT_SECONDS = 20.0
_INSERT_REFRESH_SQL = text(
    "INSERT INTO refresh_token (id, session_id, token_hash, status, created_at, expires_at) "
    "VALUES (:id, :session_id, :token_hash, 'active', now(), now() + interval '90 days')"
)


@dataclass(frozen=True)
class _Cast:
    owner: _Account
    admin: _Account
    first: _Account
    second: _Account


async def _cast(env: _Env) -> _Cast:
    return _Cast(
        await _account(env, "owner"),
        await _account(env, "admin"),
        await _account(env, "listener"),
        await _account(env, "listener"),
    )


async def _version(env: _Env, user_id: uuid.UUID) -> int:
    rows = await _fetch(env, "SELECT permissions_version AS v FROM app_user WHERE id = :id", {"id": user_id})
    return int(rows[0]["v"])


async def _user_state(env: _Env, user_id: uuid.UUID) -> dict[str, Any]:
    return (await _fetch(env, "SELECT role, status FROM app_user WHERE id = :id", {"id": user_id}))[0]


async def _audit_count(env: _Env, action: str, target_id: uuid.UUID) -> int:
    rows = await _fetch(
        env,
        "SELECT count(*) AS n FROM audit_event WHERE action = :action AND target_user_id = :id",
        {"action": action, "id": target_id},
    )
    return int(rows[0]["n"])


async def _journal(env: _Env, user_id: uuid.UUID, kind: str) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT e.generation, e.journaled_at, e.payload FROM security_journal_entry e "
        "JOIN app_user u ON u.subject_digest = e.subject_digest "
        "WHERE u.id = :id AND e.kind = :kind ORDER BY e.generation",
        {"id": user_id, "kind": kind},
    )


async def _revoked_rows(env: _Env, user_id: uuid.UUID) -> list[str]:
    rows = await _fetch(
        env,
        "SELECT permission FROM user_permission_grant WHERE user_id = :id AND granted = false",
        {"id": user_id},
    )
    return [row["permission"] for row in rows]


async def _refresh_with_known_token(env: _Env, session_id: uuid.UUID) -> tuple[uuid.UUID, str]:
    refresh_id = uuid.uuid4()
    token = build_refresh_token(session_id, generate_refresh_secret())
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            _INSERT_REFRESH_SQL,
            {"id": refresh_id, "session_id": session_id, "token_hash": hash_refresh_token(token)},
        )
    return refresh_id, token


async def _post(client: httpx.AsyncClient, who: _Account, target: uuid.UUID, action: str) -> httpx.Response:
    return await client.post(f"{_USERS_PATH}/{target}/{action}", headers=who.headers)


async def _put_role(client: httpx.AsyncClient, who: _Account, target: uuid.UUID, role: str) -> httpx.Response:
    return await client.put(f"{_USERS_PATH}/{target}/role", headers=who.headers, json={"role": role})


async def _put_revoked(
    client: httpx.AsyncClient, who: _Account, target: uuid.UUID, revoked: list[str]
) -> httpx.Response:
    return await client.put(
        f"{_USERS_PATH}/{target}/permissions", headers=who.headers, json={"revoked": revoked}
    )


def _sqlstate(error: DBAPIError) -> str | None:
    original = error.orig
    for candidate in (original, getattr(original, "__cause__", None)):
        state = getattr(candidate, "sqlstate", None)
        if state:
            return str(state)
    return None


# ---------------------------------------------------------------------------
# 1. Lectura.
# ---------------------------------------------------------------------------


async def test_list_orders_owner_admin_listeners_and_never_shows_email(env: _Env, client) -> None:
    cast = await _cast(env)
    assert (await _post(client, cast.owner, cast.first.user_id, "disable")).status_code == 204

    response = await client.get(_USERS_PATH, headers=cast.owner.headers)

    assert response.status_code == 200, response.text
    users = response.json()["users"]
    assert [user["user_id"] for user in users[:2]] == [str(cast.owner.user_id), str(cast.admin.user_id)]
    assert users[-1]["user_id"] == str(cast.first.user_id)  # desactivado: el ultimo de su rol
    assert users[-1]["status"] == "disabled"
    assert {user["role"] for user in users[2:]} == {"listener"}
    assert users[0]["is_self"] is True and users[1]["is_self"] is False
    for user in users:
        assert set(user) == {
            "user_id", "username", "display_name", "role", "status", "last_seen_at", "avatar_version", "is_self",
        }


async def test_detail_has_email_revoked_permissions_and_actions(env: _Env, client) -> None:
    cast = await _cast(env)
    assert (await _put_revoked(client, cast.owner, cast.first.user_id, [_DOWNLOADS_REQUEST])).status_code == 204

    response = await client.get(f"{_USERS_PATH}/{cast.first.user_id}", headers=cast.admin.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["email"] == f"{cast.first.username}@example.test"
    assert body["revoked_permissions"] == [_DOWNLOADS_REQUEST]
    assert _DOWNLOADS_REQUEST in body["revocable_permissions"]
    assert body["actions"]["disable"]["allowed"] is True
    peer = await client.get(f"{_USERS_PATH}/{cast.owner.user_id}", headers=cast.admin.headers)
    assert peer.json()["actions"]["disable"] == {"allowed": False, "reason": "users.target_is_owner"}


async def test_detail_404_for_unknown_and_malformed_ids(env: _Env, client) -> None:
    cast = await _cast(env)
    for bad in (str(uuid.uuid4()), "not-a-uuid"):
        response = await client.get(f"{_USERS_PATH}/{bad}", headers=cast.owner.headers)
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "users.not_found"
    # users.manage sin users.read no es construible: el unico permiso retirable es downloads.request, y
    # users.read / users.manage vienen juntos en el paquete del Admin. Se omite.


# ---------------------------------------------------------------------------
# 2. Desactivar / reactivar.
# ---------------------------------------------------------------------------


async def test_disable_revokes_everything_and_the_next_request_is_account_disabled(env: _Env, client) -> None:
    cast = await _cast(env)
    target = cast.first
    second_session, second_token, family = await _insert_session(env, target.user_id, with_refresh=True)
    assert family is not None
    known_family, known_token = await _refresh_with_known_token(env, target.session_id)
    before = await _version(env, target.user_id)
    assert (await client.get(_BOOTSTRAP_PATH, headers=target.headers)).status_code == 200

    response = await _post(client, cast.admin, target.user_id, "disable")

    assert response.status_code == 204, response.text
    assert (await _user_state(env, target.user_id))["status"] == "disabled"
    assert await _version(env, target.user_id) == before + 1
    for session_id in (target.session_id, second_session):
        row = await _session_row(env, session_id)
        assert row["revoked_at"] is not None
        assert row["revoke_reason"] == "account_disabled"
    for refresh_id in (family, known_family):
        row = await _refresh_row(env, refresh_id)
        assert row["status"] == "revoked" and row["revoke_reason"] == "account_disabled"
    # Los de otro usuario, intactos.
    assert (await _session_row(env, cast.second.session_id))["revoked_at"] is None

    for headers in (target.headers, {"Authorization": f"Bearer {second_token}"}):
        after = await client.get(_BOOTSTRAP_PATH, headers=headers)
        assert after.status_code == 401
        assert after.json()["code"] == "auth.account_disabled"
    refreshed = await client.post(_REFRESH_PATH, json={"refresh_token": known_token})
    assert refreshed.status_code == 401
    assert refreshed.json()["code"] == "auth.account_disabled"

    assert await _audit_count(env, "users.disable", target.user_id) == 1
    mirror = await _journal(env, target.user_id, "user_disabled")
    assert len(mirror) == 1 and mirror[0]["journaled_at"] is not None


async def test_enable_reactivates_bumps_version_once_and_audits(env: _Env, client) -> None:
    cast = await _cast(env)
    target = cast.first
    assert (await _post(client, cast.owner, target.user_id, "disable")).status_code == 204
    disabled_version = await _version(env, target.user_id)

    response = await _post(client, cast.owner, target.user_id, "enable")

    assert response.status_code == 204, response.text
    assert (await _user_state(env, target.user_id))["status"] == "active"
    assert await _version(env, target.user_id) == disabled_version + 1
    assert await _audit_count(env, "users.enable", target.user_id) == 1
    mirror = await _journal(env, target.user_id, "user_enabled")
    assert len(mirror) == 1 and mirror[0]["journaled_at"] is not None
    # Las sesiones revocadas no resucitan: el titular tiene que iniciar sesion de nuevo.
    assert (await client.get(_BOOTSTRAP_PATH, headers=target.headers)).status_code == 401
    # Estados que no admiten la accion: 409.
    again = await _post(client, cast.owner, target.user_id, "enable")
    assert again.status_code == 409 and again.json()["code"] == "users.target_not_disabled"


async def test_disable_twice_is_409_and_writes_nothing_more(env: _Env, client) -> None:
    cast = await _cast(env)
    assert (await _post(client, cast.owner, cast.first.user_id, "disable")).status_code == 204
    version = await _version(env, cast.first.user_id)

    again = await _post(client, cast.owner, cast.first.user_id, "disable")

    assert again.status_code == 409 and again.json()["code"] == "users.target_disabled"
    assert await _version(env, cast.first.user_id) == version
    assert await _audit_count(env, "users.disable", cast.first.user_id) == 1
    assert len(await _journal(env, cast.first.user_id, "user_disabled")) == 1


# ---------------------------------------------------------------------------
# 3. Rol.
# ---------------------------------------------------------------------------


async def test_role_promote_and_demote_write_version_audit_and_journal(env: _Env, client) -> None:
    cast = await _cast(env)
    target = cast.first
    start = await _version(env, target.user_id)

    promote = await _put_role(client, cast.owner, target.user_id, "admin")

    assert promote.status_code == 204, promote.text
    assert (await _user_state(env, target.user_id))["role"] == "admin"
    assert await _version(env, target.user_id) == start + 1
    assert await _audit_count(env, "users.role.change", target.user_id) == 1
    rows = await _journal(env, target.user_id, "role_changed")
    assert len(rows) == 1 and rows[0]["payload"] == {"from": "listener", "to": "admin"}
    assert rows[0]["journaled_at"] is not None

    demote = await _put_role(client, cast.owner, target.user_id, "listener")

    assert demote.status_code == 204, demote.text
    assert (await _user_state(env, target.user_id))["role"] == "listener"
    assert await _version(env, target.user_id) == start + 2
    assert len(await _journal(env, target.user_id, "role_changed")) == 2


async def test_role_noop_writes_nothing(env: _Env, client) -> None:
    cast = await _cast(env)
    version = await _version(env, cast.first.user_id)

    response = await _put_role(client, cast.owner, cast.first.user_id, "listener")

    assert response.status_code == 204, response.text
    assert await _version(env, cast.first.user_id) == version
    assert await _audit_count(env, "users.role.change", cast.first.user_id) == 0
    assert await _journal(env, cast.first.user_id, "role_changed") == []


async def test_role_denials_have_their_stable_codes_and_write_nothing(env: _Env, client) -> None:
    cast = await _cast(env)
    other_admin = await _account(env, "admin")
    disabled = cast.second
    assert (await _post(client, cast.owner, disabled.user_id, "disable")).status_code == 204
    snapshot = {
        user.user_id: (await _user_state(env, user.user_id), await _version(env, user.user_id))
        for user in (cast.owner, cast.admin, other_admin, cast.first, disabled)
    }
    journal_before = await _fetch(env, "SELECT count(*) AS n FROM security_journal_entry", {})

    cases: list[tuple[_Account, uuid.UUID, str, int, str]] = [
        (cast.owner, cast.first.user_id, "owner", 400, "users.role_not_assignable"),
        (cast.owner, cast.first.user_id, "superuser", 400, "users.role_not_assignable"),
        (cast.owner, cast.owner.user_id, "listener", 403, "users.target_is_self"),
        (cast.admin, other_admin.user_id, "listener", 403, "users.target_is_peer_admin"),
        (cast.admin, cast.owner.user_id, "listener", 403, "users.target_is_owner"),
        (cast.admin, cast.first.user_id, "admin", 403, "auth.permission_denied"),
        (cast.owner, disabled.user_id, "admin", 409, "users.target_disabled"),
    ]
    for actor, target, role, status, code in cases:
        response = await _put_role(client, actor, target, role)
        assert (response.status_code, response.json()["code"]) == (status, code), (role, response.text)

    for user_id, (state, version) in snapshot.items():
        if user_id == disabled.user_id:
            continue  # su fila ya estaba desactivada; sus campos de rol/estado se comprueban abajo
        assert (await _user_state(env, user_id), await _version(env, user_id)) == (state, version)
    assert (await _user_state(env, disabled.user_id)) == snapshot[disabled.user_id][0]
    assert await _version(env, disabled.user_id) == snapshot[disabled.user_id][1]
    assert await _fetch(env, "SELECT count(*) AS n FROM security_journal_entry", {}) == journal_before
    rows = await _fetch(env, "SELECT count(*) AS n FROM audit_event WHERE action = 'users.role.change'", {})
    assert rows[0]["n"] == 0


# ---------------------------------------------------------------------------
# 4. Permisos.
# ---------------------------------------------------------------------------


async def _effective_permissions(client: httpx.AsyncClient, who: _Account) -> list[str]:
    response = await client.get(_BOOTSTRAP_PATH, headers=who.headers)
    assert response.status_code == 200, response.text
    return response.json()["permissions"]


async def test_revoke_then_restore_downloads_request(env: _Env, client) -> None:
    cast = await _cast(env)
    target = cast.first
    start = await _version(env, target.user_id)
    assert _DOWNLOADS_REQUEST in await _effective_permissions(client, target)

    revoke = await _put_revoked(client, cast.admin, target.user_id, [_DOWNLOADS_REQUEST])

    assert revoke.status_code == 204, revoke.text
    assert await _revoked_rows(env, target.user_id) == [_DOWNLOADS_REQUEST]
    assert await _version(env, target.user_id) == start + 1
    assert _DOWNLOADS_REQUEST not in await _effective_permissions(client, target)
    assert await _audit_count(env, "users.permissions.change", target.user_id) == 1
    rows = await _journal(env, target.user_id, "permissions_changed")
    assert len(rows) == 1 and rows[0]["payload"] == {"revoked": [_DOWNLOADS_REQUEST], "restored": []}

    noop = await _put_revoked(client, cast.admin, target.user_id, [_DOWNLOADS_REQUEST])
    assert noop.status_code == 204, noop.text
    assert await _version(env, target.user_id) == start + 1
    assert await _audit_count(env, "users.permissions.change", target.user_id) == 1
    assert len(await _journal(env, target.user_id, "permissions_changed")) == 1

    restore = await _put_revoked(client, cast.admin, target.user_id, [])

    assert restore.status_code == 204, restore.text
    assert await _revoked_rows(env, target.user_id) == []
    assert (
        await _fetch(env, "SELECT count(*) AS n FROM user_permission_grant WHERE user_id = :id", {"id": target.user_id})
    )[0]["n"] == 0  # devolver borra la fila, no la deja con granted = true
    assert await _version(env, target.user_id) == start + 2
    assert _DOWNLOADS_REQUEST in await _effective_permissions(client, target)
    rows = await _journal(env, target.user_id, "permissions_changed")
    assert [row["payload"] for row in rows][-1] == {"revoked": [], "restored": [_DOWNLOADS_REQUEST]}

    empty_noop = await _put_revoked(client, cast.admin, target.user_id, [])
    assert empty_noop.status_code == 204
    assert await _version(env, target.user_id) == start + 2
    assert await _audit_count(env, "users.permissions.change", target.user_id) == 2


async def test_non_revocable_permission_is_400_and_writes_nothing(env: _Env, client) -> None:
    cast = await _cast(env)
    version = await _version(env, cast.first.user_id)

    for bad in ("users.read", "no.such.permission"):
        response = await _put_revoked(client, cast.owner, cast.first.user_id, [bad])
        assert response.status_code == 400, response.text
        assert response.json()["code"] == "users.permission_not_revocable"

    assert await _revoked_rows(env, cast.first.user_id) == []
    assert await _version(env, cast.first.user_id) == version
    assert await _audit_count(env, "users.permissions.change", cast.first.user_id) == 0
    assert await _journal(env, cast.first.user_id, "permissions_changed") == []


# ---------------------------------------------------------------------------
# 5. B1 con el diario no escribible.
# ---------------------------------------------------------------------------


async def test_unwritable_journal_restrictive_goes_through_expansive_is_503_with_nothing_written(
    env: _Env, client
) -> None:
    cast = await _cast(env)
    demotable = await _account(env, "admin")
    promotable = cast.second
    # Estado de partida con el diario sano: un desactivado, un permiso retirado.
    assert (await _post(client, cast.owner, cast.first.user_id, "disable")).status_code == 204
    assert (await _put_revoked(client, cast.owner, promotable.user_id, [_DOWNLOADS_REQUEST])).status_code == 204
    env.directory_in_use = env.unwritable_directory

    # Restrictivas: pasan, la linea queda sin anexar.
    disable = await _post(client, cast.owner, cast.admin.user_id, "disable")
    demote = await _put_role(client, cast.owner, demotable.user_id, "listener")
    assert (disable.status_code, demote.status_code) == (204, 204), (disable.text, demote.text)
    assert (await _user_state(env, cast.admin.user_id))["status"] == "disabled"
    assert (await _user_state(env, demotable.user_id))["role"] == "listener"
    assert [row["journaled_at"] for row in await _journal(env, cast.admin.user_id, "user_disabled")] == [None]
    assert [row["journaled_at"] for row in await _journal(env, demotable.user_id, "role_changed")] == [None]

    third = await _account(env, "listener")
    revoke_ok = await _put_revoked(client, cast.owner, third.user_id, [_DOWNLOADS_REQUEST])
    assert revoke_ok.status_code == 204, revoke_ok.text
    assert [row["journaled_at"] for row in await _journal(env, third.user_id, "permissions_changed")] == [None]

    # Expansivas: 503 y cero filas cambiadas.
    watched = (cast.first, promotable, third)
    versions = {user.user_id: await _version(env, user.user_id) for user in watched}
    journal_count = (await _fetch(env, "SELECT count(*) AS n FROM security_journal_entry", {}))[0]["n"]
    audit_count = (await _fetch(env, "SELECT count(*) AS n FROM audit_event", {}))[0]["n"]

    enable = await _post(client, cast.owner, cast.first.user_id, "enable")
    promote = await _put_role(client, cast.owner, promotable.user_id, "admin")
    restore = await _put_revoked(client, cast.owner, promotable.user_id, [])

    for response in (enable, promote, restore):
        assert response.status_code == 503, response.text
        assert response.json()["code"] == "journal.unavailable"
    assert (await _user_state(env, cast.first.user_id))["status"] == "disabled"
    assert (await _user_state(env, promotable.user_id))["role"] == "listener"
    assert await _revoked_rows(env, promotable.user_id) == [_DOWNLOADS_REQUEST]
    for user in watched:
        assert await _version(env, user.user_id) == versions[user.user_id]
    assert (await _fetch(env, "SELECT count(*) AS n FROM security_journal_entry", {}))[0]["n"] == journal_count
    assert (await _fetch(env, "SELECT count(*) AS n FROM audit_event", {}))[0]["n"] == audit_count


# ---------------------------------------------------------------------------
# 6. Migracion 0061: privilegios de columna del rol de la app.
# ---------------------------------------------------------------------------


async def test_migration_0061_app_role_cannot_write_granted(env: _Env) -> None:
    listener = await _account(env, "listener")
    version = await _fetch(env, "SELECT version_num FROM alembic_version", {})
    assert int(version[0]["version_num"][:4]) >= 61
    try:
        with pytest.raises(DBAPIError) as insert_with_granted:
            async with env.app_engine.begin() as connection:
                await connection.execute(
                    text(
                        "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
                        "VALUES (:id, :permission, true, now())"
                    ),
                    {"id": listener.user_id, "permission": _DOWNLOADS_REQUEST},
                )
        assert _sqlstate(insert_with_granted.value) == "42501"
        assert await _revoked_rows(env, listener.user_id) == []

        async with env.app_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO user_permission_grant (user_id, permission, created_at) "
                    "VALUES (:id, :permission, now())"
                ),
                {"id": listener.user_id, "permission": _DOWNLOADS_REQUEST},
            )
        assert await _revoked_rows(env, listener.user_id) == [_DOWNLOADS_REQUEST]  # granted = false por defecto

        with pytest.raises(DBAPIError) as update_granted:
            async with env.app_engine.begin() as connection:
                await connection.execute(
                    text("UPDATE user_permission_grant SET granted = true WHERE user_id = :id"),
                    {"id": listener.user_id},
                )
        assert _sqlstate(update_granted.value) == "42501"
        assert await _revoked_rows(env, listener.user_id) == [_DOWNLOADS_REQUEST]
    finally:
        async with env.owner_engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM user_permission_grant WHERE user_id = :id"), {"id": listener.user_id}
            )


# ---------------------------------------------------------------------------
# 7 y 8. Carreras.
# ---------------------------------------------------------------------------


async def test_actor_disabled_between_session_validation_and_the_lock_is_denied(env: _Env, client) -> None:
    cast = await _cast(env)
    admin, target = cast.admin, cast.first
    task: asyncio.Task[httpx.Response] | None = None
    async with env.owner_engine.connect() as holder:
        try:
            await holder.begin()
            holder_pid = (await holder.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            # El Owner "va por delante": tiene la fila del Admin cuando este ya paso la validacion de sesion.
            await holder.execute(text("SELECT id FROM app_user WHERE id = :id FOR UPDATE"), {"id": admin.user_id})
            task = asyncio.create_task(_put_revoked(client, admin, target.user_id, [_DOWNLOADS_REQUEST]))
            assert await _wait_for_lock_waiter(env.owner_engine, holder_pid), "el Admin no llego a esperar el candado"
            await holder.execute(
                text("UPDATE app_user SET status = 'disabled' WHERE id = :id"), {"id": admin.user_id}
            )
            await holder.commit()
            response = await asyncio.wait_for(task, _WAIT_SECONDS)
        finally:
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if holder.in_transaction():
                await holder.rollback()

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "auth.permission_denied"
    assert await _revoked_rows(env, target.user_id) == []
    assert await _audit_count(env, "users.permissions.change", target.user_id) == 0
    assert await _journal(env, target.user_id, "permissions_changed") == []


async def test_crossed_operations_finish_without_deadlock(env: _Env, client) -> None:
    cast = await _cast(env)

    responses = await asyncio.wait_for(
        asyncio.gather(
            _post(client, cast.owner, cast.first.user_id, "disable"),
            _put_revoked(client, cast.admin, cast.second.user_id, [_DOWNLOADS_REQUEST]),
        ),
        _WAIT_SECONDS,
    )

    assert [response.status_code for response in responses] == [204, 204], [r.text for r in responses]
    assert (await _user_state(env, cast.first.user_id))["status"] == "disabled"
    assert await _revoked_rows(env, cast.second.user_id) == [_DOWNLOADS_REQUEST]
    first_line = (await _journal(env, cast.first.user_id, "user_disabled"))[0]["generation"]
    second_line = (await _journal(env, cast.second.user_id, "permissions_changed"))[0]["generation"]
    assert first_line != second_line and min(first_line, second_line) > env.base  # el contador las serializo
