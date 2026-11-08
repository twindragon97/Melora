"""`DELETE /api/v1/admin/users/{id}` por la app HTTP real contra `melora_ci` (M24a-5 I2).

El servicio, la consola y la funcion SQL ya tienen sus pruebas (`test_user_account_deletion_service.py`,
`test_user_deletion.py`, `test_delete_user_account_function.py`); aqui van la ruta de extremo a extremo y dos
pruebas de deriva del esquema: los permisos de `melora_app` sobre el registro de tablas por usuario y las claves
foraneas hacia `app_user` que podrian hacer fallar el borrado.
"""

from __future__ import annotations

import httpx
from sqlalchemy import text

from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    _fetch,
    client,
    env,
)

from melora.data.user_scoped_tables import USER_SCOPED_TABLES

_APP_ROLE = "melora_app"
_AUTHENTICATED_PATH = "/api/v1/me/bootstrap"


def _delete_path(target: _Account) -> str:
    return f"/api/v1/admin/users/{target.user_id}"


async def _reauth(env: _Env, who: _Account) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE session SET reauth_at = now() WHERE id = :id"), {"id": who.session_id}
        )


async def _user_exists(env: _Env, user_id) -> bool:
    rows = await _fetch(env, "SELECT 1 FROM app_user WHERE id = :id", {"id": user_id})
    return bool(rows)


async def test_owner_deletes_a_listener_over_http_with_recent_reauth(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    listener = await _account(env, "listener")
    assert (await client.get(_AUTHENTICATED_PATH, headers=listener.headers)).status_code == 200
    await _reauth(env, owner)

    response = await client.delete(_delete_path(listener), headers=owner.headers)

    assert response.status_code == 204, response.text
    assert not await _user_exists(env, listener.user_id)
    assert (await client.get(_delete_path(listener), headers=owner.headers)).status_code == 404
    assert (await client.get(_AUTHENTICATED_PATH, headers=listener.headers)).status_code == 401
    assert await _user_exists(env, owner.user_id)


async def test_delete_without_recent_reauth_is_403_and_deletes_nothing(env: _Env, client: httpx.AsyncClient) -> None:
    owner = await _account(env, "owner")
    listener = await _account(env, "listener")

    response = await client.delete(_delete_path(listener), headers=owner.headers)

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "auth.reauth_required"
    assert await _user_exists(env, listener.user_id)
    assert (await client.get(_AUTHENTICATED_PATH, headers=listener.headers)).status_code == 200


async def test_app_role_can_delete_from_every_registered_user_scoped_table(env: _Env) -> None:
    rows = await _fetch(
        env,
        "SELECT t AS table_name, has_table_privilege(:role, 'public.' || t, 'DELETE') AS allowed "
        "FROM unnest(CAST(:tables AS text[])) AS t",
        {"role": _APP_ROLE, "tables": list(USER_SCOPED_TABLES)},
    )

    assert len(rows) == len(USER_SCOPED_TABLES)
    missing = sorted(row["table_name"] for row in rows if not row["allowed"])
    assert missing == [], f"{_APP_ROLE} no puede DELETE en: {missing}"


async def test_no_foreign_key_to_app_user_can_block_the_deletion(env: _Env) -> None:
    # La funcion borra primero el estado privado y despues `app_user`; una FK sin cascada ni SET NULL desde
    # otra tabla haria fallar el borrado. La unica permitida es la de la auditoria (`ON DELETE RESTRICT`),
    # que la funcion seudonimiza antes de borrar al usuario.
    blocking = await _fetch(
        env,
        "SELECT conrelid::regclass::text AS table_name, conname FROM pg_constraint "
        "WHERE contype = 'f' AND confrelid = 'public.app_user'::regclass "
        "AND confdeltype IN ('a', 'r') ORDER BY 1, 2",
        {},
    )

    assert {row["table_name"] for row in blocking} <= {"audit_event"}, blocking
