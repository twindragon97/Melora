"""`PermissionStore.load_current` contra la `melora_ci` real y con el motor de `melora_app` (M24c-1b I3).

`load_current` existe para que la relectura posterior a una anotacion use el rol *de ahora*, no el que leyo
`require_session`. Aqui se comprueba contra filas reales: rol, estado y concesiones salen de una sola consulta.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_PREFIX = "lcur-"
_PASSWORD_HASH = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"

_INSERT_USER = text(
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, created_at, "
    "updated_at, subject_digest, digest_key_version) VALUES (:id, :username, :username || '@x.test', "
    ":username, :hash, :role, :status, now(), now(), "
    f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)
_INSERT_GRANT = text(
    "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
    "VALUES (:id, :permission, :granted, now())"
)


@dataclass
class Env:
    owner_engine: AsyncEngine
    store: PermissionStore


async def _wipe(owner_engine: AsyncEngine) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM app_user WHERE username LIKE :p"), {"p": _PREFIX + "%"}
        )


@pytest.fixture
async def env(test_db_env: Settings) -> AsyncIterator[Env]:
    await apply_migrations()
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    await _wipe(owner_engine)
    try:
        yield Env(owner_engine, PermissionStore(app_engine))
    finally:
        await _wipe(owner_engine)
        await owner_engine.dispose()
        await app_engine.dispose()


async def _user(env: Env, role: str, status: str = "active") -> uuid.UUID:
    user_id = uuid.uuid4()
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            _INSERT_USER,
            {"id": user_id, "username": _PREFIX + user_id.hex[:12], "role": role, "status": status, "hash": _PASSWORD_HASH},
        )
    return user_id


async def test_admin_without_grants_then_demoted_reads_the_fresh_role(env: Env) -> None:
    user_id = await _user(env, "admin")

    before = await env.store.load_current(user_id)
    assert before.role is Role.ADMIN
    assert before.status == "active"
    assert Permission.DOWNLOADS_QUEUE_READ in before.effective.permissions

    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE app_user SET role = 'listener' WHERE id = :id"), {"id": user_id}
        )

    after = await env.store.load_current(user_id)
    assert after.role is Role.LISTENER
    assert Permission.DOWNLOADS_QUEUE_READ not in after.effective.permissions


async def test_disabled_account_reports_its_status(env: Env) -> None:
    user_id = await _user(env, "listener", status="disabled")

    current = await env.store.load_current(user_id)

    assert current.status == "disabled"
    assert current.role is Role.LISTENER


async def test_explicit_grant_is_included_and_explicit_denial_is_removed(env: Env) -> None:
    listener = await _user(env, "listener")
    admin = await _user(env, "admin")
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            _INSERT_GRANT,
            {"id": listener, "permission": Permission.DOWNLOADS_QUEUE_READ.value, "granted": True},
        )
        await connection.execute(
            _INSERT_GRANT,
            {"id": admin, "permission": Permission.DOWNLOADS_QUEUE_READ.value, "granted": False},
        )

    granted = await env.store.load_current(listener)
    denied = await env.store.load_current(admin)

    assert Permission.DOWNLOADS_QUEUE_READ in granted.effective.permissions
    assert Permission.DOWNLOADS_QUEUE_READ not in denied.effective.permissions


async def test_unknown_user_raises(env: Env) -> None:
    with pytest.raises(UnknownUserError):
        await env.store.load_current(uuid.uuid4())
