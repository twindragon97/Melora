"""`OwnerTransferService` contra la `melora_ci` real y con el motor de `melora_app` (M24a-6 I1a).

Las pruebas unitarias usan dobles; aqui se recorre el camino de produccion: el motor de
`settings.app_database_url`, el `PermissionStore` real, el indice unico `ux_app_user_single_owner` y el diario.
La ruta HTTP es de otra pieza y no se prueba aqui.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.owner_transfer import (
    NotOwner,
    OwnerTransferred,
    OwnerTransferService,
    TargetIsSelf,
    TargetNotActiveAdmin,
)
from melora.identity.permission_store import PermissionStore
from melora.platform.config import Settings
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.startup import read_mirror_state
from melora.platform.security_journal.writer import flush, journal_path, preflight
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_KEYRING

_PREFIX = "xfer-"
_PASSWORD_HASH = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"

_INSERT_USER = text(
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, created_at, "
    "updated_at, subject_digest, digest_key_version) VALUES (:id, :username, :username || '@x.test', "
    ":username, :hash, :role, :status, now(), now(), "
    f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)
_INSERT_SESSION = text(
    "INSERT INTO session (id, user_id, access_token_hash, access_token_expires_at, device_name, platform, "
    "remember_device, created_at, last_seen_at, expires_at, absolute_expires_at) VALUES (:id, :user_id, "
    ":hash, now() + interval '15 minutes', 'Test device', 'unknown', false, now(), now(), "
    "now() + interval '1 day', '2999-01-01T00:00:00Z')"
)
_INSERT_RESET = text(
    "INSERT INTO credential_reset (id, user_id, token_hash, created_by_user_id, created_at, expires_at, "
    "link_base_url) VALUES (:id, :user, :hash, :issuer, now(), now() + interval '1 hour', 'http://x.test')"
)


@dataclass
class Env:
    settings: Settings
    owner_engine: AsyncEngine
    app_engine: AsyncEngine
    journal_file: Path


async def _wipe(settings: Settings) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE audit_event, user_tombstone, security_journal_entry"))
            await connection.execute(text("DELETE FROM keyring_check"))
            await connection.execute(text("DELETE FROM credential_reset WHERE link_base_url = 'http://x.test'"))
            await connection.execute(
                text("DELETE FROM app_user WHERE username LIKE :p"), {"p": _PREFIX + "%"}
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def env(test_db_env: Settings, tmp_path: Path) -> AsyncIterator[Env]:
    await apply_migrations()
    await _wipe(test_db_env)
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    journal_file = journal_path(tmp_path)
    state = await read_mirror_state(owner_engine)
    if state.generation > 0:
        seed, _ = build_line(
            kind="journal_initialized",
            instance_id=uuid.UUID(state.instance_id),
            generation=state.generation,
            at=datetime.now(UTC),
            subject_digest=None,
            digest_key_version=None,
            payload={},
            prev=GENESIS_PREV,
        )
        journal_file.write_bytes((seed + "\n").encode("utf-8"))
    try:
        yield Env(test_db_env, owner_engine, app_engine, journal_file)
    finally:
        await owner_engine.dispose()
        await app_engine.dispose()
        await _wipe(test_db_env)


async def _execute(env: Env, sql: Any, params: dict[str, Any]) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(sql if not isinstance(sql, str) else text(sql), params)


async def _scalar(env: Env, sql: str, **params: Any) -> Any:
    async with env.owner_engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar_one()


async def _user(env: Env, role: str, status: str = "active") -> tuple[uuid.UUID, uuid.UUID]:
    """Un usuario con una sesion viva. Devuelve (user_id, session_id)."""
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    await _execute(
        env,
        _INSERT_USER,
        {"id": user_id, "username": _PREFIX + user_id.hex[:12], "role": role, "status": status, "hash": _PASSWORD_HASH},
    )
    await _execute(env, _INSERT_SESSION, {"id": session_id, "user_id": user_id, "hash": os.urandom(32)})
    return user_id, session_id


async def _reset(env: Env, user_id: uuid.UUID, issuer: uuid.UUID) -> uuid.UUID:
    reset_id = uuid.uuid4()
    await _execute(
        env, _INSERT_RESET, {"id": reset_id, "user": user_id, "hash": os.urandom(32), "issuer": issuer}
    )
    return reset_id


def _service(env: Env) -> OwnerTransferService:
    async def real_flush() -> int:
        return await flush(env.app_engine, env.journal_file)

    return OwnerTransferService(
        engine=env.app_engine,
        permission_store=PermissionStore(env.app_engine),
        journal_preflight=lambda klass: preflight(klass, journal_file=env.journal_file, keyring=TEST_KEYRING),
        journal_flush=real_flush,
    )


async def _state(env: Env, *user_ids: uuid.UUID) -> dict[str, Any]:
    async with env.owner_engine.connect() as connection:
        users = (
            await connection.execute(
                text("SELECT id, role, permissions_version FROM app_user WHERE id = ANY(:ids) ORDER BY id"),
                {"ids": list(user_ids)},
            )
        ).all()
        sessions = (
            await connection.execute(
                text("SELECT id, revoked_at IS NOT NULL FROM session WHERE user_id = ANY(:ids) ORDER BY id"),
                {"ids": list(user_ids)},
            )
        ).all()
    return {
        "users": [tuple(row) for row in users],
        "sessions": [tuple(row) for row in sessions],
        "audit": await _scalar(env, "SELECT count(*) FROM audit_event"),
        "journal": await _scalar(env, "SELECT count(*) FROM security_journal_entry WHERE kind = 'owner_transferred'"),
    }


async def _owner_count(env: Env) -> int:
    return await _scalar(env, "SELECT count(*) FROM app_user WHERE role = 'owner'")


async def test_a_transfer_leaves_exactly_one_owner_and_records_everything(env: Env) -> None:
    owner_id, owner_session = await _user(env, "owner")
    admin_id, admin_session = await _user(env, "admin")
    version_before = {
        user_id: await _scalar(env, "SELECT permissions_version FROM app_user WHERE id = :u", u=user_id)
        for user_id in (owner_id, admin_id)
    }

    result = await _service(env).transfer(actor_id=owner_id, session_id=owner_session, target_id=admin_id)

    assert result == OwnerTransferred()
    assert await _owner_count(env) == 1
    assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=admin_id) == "owner"
    assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=owner_id) == "admin"
    for user_id in (owner_id, admin_id):
        assert await _scalar(
            env, "SELECT permissions_version FROM app_user WHERE id = :u", u=user_id
        ) > version_before[user_id]
    assert await _scalar(env, "SELECT revoked_at IS NOT NULL FROM session WHERE id = :s", s=admin_session) is True
    assert await _scalar(env, "SELECT revoked_at IS NULL FROM session WHERE id = :s", s=owner_session) is True
    assert await _scalar(env, "SELECT count(*) FROM audit_event WHERE action = 'owner.transfer'") == 1

    outgoing_digest = await _scalar(env, "SELECT encode(subject_digest, 'hex') FROM app_user WHERE id = :u", u=owner_id)
    incoming_digest = await _scalar(env, "SELECT encode(subject_digest, 'hex') FROM app_user WHERE id = :u", u=admin_id)
    async with env.owner_engine.connect() as connection:
        entries = (
            await connection.execute(
                text(
                    "SELECT encode(subject_digest, 'hex') AS subject, payload FROM security_journal_entry "
                    "WHERE kind = 'owner_transferred'"
                )
            )
        ).mappings().all()
    (entry,) = entries
    assert entry["subject"] == outgoing_digest
    payload = entry["payload"] if isinstance(entry["payload"], dict) else json.loads(entry["payload"])
    assert payload == {"to_digest": incoming_digest}


async def test_demoting_before_promoting_is_what_keeps_the_single_owner_index_happy(env: Env) -> None:
    """Esta prueba pasa con el orden correcto; la mutacion (promover antes) la pone en rojo por el indice."""
    owner_id, owner_session = await _user(env, "owner")
    admin_id, _ = await _user(env, "admin")

    result = await _service(env).transfer(actor_id=owner_id, session_id=owner_session, target_id=admin_id)

    assert result == OwnerTransferred()
    assert await _owner_count(env) == 1


@pytest.mark.parametrize("case", ["listener", "disabled_admin", "self"])
async def test_a_target_that_cannot_receive_the_role_changes_nothing(env: Env, case: str) -> None:
    owner_id, owner_session = await _user(env, "owner")
    if case == "listener":
        target_id, _ = await _user(env, "listener")
    elif case == "disabled_admin":
        target_id, _ = await _user(env, "admin", status="disabled")
    else:
        target_id = owner_id
    before = await _state(env, owner_id, target_id)

    result = await _service(env).transfer(actor_id=owner_id, session_id=owner_session, target_id=target_id)

    assert isinstance(result, TargetIsSelf if case == "self" else TargetNotActiveAdmin)
    assert await _state(env, owner_id, target_id) == before
    assert before["audit"] == 0 and before["journal"] == 0
    assert await _owner_count(env) == 1
    assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=owner_id) == "owner"


async def test_two_simultaneous_transfers_from_the_same_owner_have_one_winner(env: Env) -> None:
    owner_id, owner_session = await _user(env, "owner")
    admin_a, _ = await _user(env, "admin")
    admin_b, _ = await _user(env, "admin")

    # Dos servicios con motores propios: dos conexiones reales compitiendo por la fila del Owner.
    other_engine = create_async_engine(env.settings.app_database_url, poolclass=NullPool)
    try:
        second = OwnerTransferService(
            engine=other_engine,
            permission_store=PermissionStore(other_engine),
            journal_preflight=lambda klass: preflight(klass, journal_file=env.journal_file, keyring=TEST_KEYRING),
            journal_flush=lambda: flush(other_engine, env.journal_file),
        )
        results = await asyncio.gather(
            _service(env).transfer(actor_id=owner_id, session_id=owner_session, target_id=admin_a),
            second.transfer(actor_id=owner_id, session_id=owner_session, target_id=admin_b),
        )
    finally:
        await other_engine.dispose()

    assert sorted(type(result).__name__ for result in results) == ["NotOwner", "OwnerTransferred"]
    assert any(isinstance(result, NotOwner) for result in results)
    assert await _owner_count(env) == 1
    assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=owner_id) == "admin"
    assert await _scalar(env, "SELECT count(*) FROM audit_event WHERE action = 'owner.transfer'") == 1


async def test_pending_resets_issued_by_the_outgoing_or_on_the_incoming_are_revoked(env: Env) -> None:
    owner_id, owner_session = await _user(env, "owner")
    admin_id, _ = await _user(env, "admin")
    listener_id, _ = await _user(env, "listener")
    issued_by_outgoing = await _reset(env, listener_id, owner_id)
    on_incoming = await _reset(env, admin_id, owner_id)
    other_listener_id, _ = await _user(env, "listener")
    unrelated = await _reset(env, other_listener_id, other_listener_id)

    result = await _service(env).transfer(actor_id=owner_id, session_id=owner_session, target_id=admin_id)

    assert result == OwnerTransferred()
    for reset_id in (issued_by_outgoing, on_incoming):
        assert await _scalar(env, "SELECT revoked_at IS NOT NULL FROM credential_reset WHERE id = :r", r=reset_id) is True
    assert await _scalar(env, "SELECT revoked_at IS NULL FROM credential_reset WHERE id = :r", r=unrelated) is True
