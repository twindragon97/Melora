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
from melora.identity.permissions import REASON_TARGET_IS_OWNER, Role
from melora.identity.user_access_change import AccessChanged, UserAccessService
from melora.identity.user_status_change import ActionDenied, StatusChanged, UserStatusService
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


_WAITING_ON_ROW_LOCK = text(
    # `pg_stat_activity` oculta `wait_event` y `query` de las conexiones de otro rol (`melora_app`), pero
    # `pg_locks` no: el primero que espera una fila bloqueada espera el `transactionid` de quien la tiene y
    # los siguientes, el `tuple` de esa fila. El orden queda fijado porque todos esperan en la MISMA primera
    # fila: el primero toma el lock `tuple` y el segundo espera ese `tuple`. Con un tercer competidor o
    # bloqueando filas distintas vuelve la intermitencia. Los `tuple` se filtran a `app_user`.
    "SELECT count(DISTINCT l.pid) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
    "WHERE NOT l.granted AND a.datname = current_database() AND ("
    "l.locktype = 'transactionid' OR (l.locktype = 'tuple' AND l.relation = 'app_user'::regclass))"
)
_LOCK_WAIT_TIMEOUT_SECONDS = 10.0


async def _wait_for_waiters(env: Env, expected: int) -> None:
    """Sondea `pg_locks` hasta que `expected` conexiones esperan un `FOR UPDATE` de `app_user`."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _LOCK_WAIT_TIMEOUT_SECONDS
    waiting = 0
    while loop.time() < deadline:
        waiting = await _scalar_waiting(env)
        if waiting >= expected:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(
        f"solo {waiting} de {expected} operaciones esperan el bloqueo de la fila: no hay solapamiento forzado "
        "(falta el FOR UPDATE o la operacion no llego a la fila)"
    )


async def _scalar_waiting(env: Env) -> int:
    async with env.owner_engine.connect() as connection:
        return (await connection.execute(_WAITING_ON_ROW_LOCK)).scalar_one()


async def _race(env: Env, locked_ids: list[uuid.UUID], *operations: Any) -> list[Any]:
    """Lanza las operaciones en orden mientras otra transaccion tiene bloqueadas las filas `locked_ids`.

    Cada operacion se lanza cuando la anterior ya espera el bloqueo. El orden queda fijado porque todas esperan
    en la misma primera fila: la primera toma el lock `tuple` y la segunda espera ese `tuple`. Con un tercer
    competidor o bloqueando filas distintas vuelve la intermitencia. Al terminar se suelta el bloqueo y se
    esperan todas, con tope; si algo falla o vence, las tareas se cancelan y se esperan.
    """
    tasks: list[asyncio.Task[Any]] = []
    async with env.owner_engine.connect() as blocker:
        transaction = await blocker.begin()
        try:
            for user_id in sorted(locked_ids):
                await blocker.execute(
                    text("SELECT 1 FROM app_user WHERE id = :u FOR UPDATE"), {"u": user_id}
                )
            for index, operation in enumerate(operations, start=1):
                tasks.append(asyncio.create_task(operation()))
                await _wait_for_waiters(env, index)
            await transaction.rollback()
            return list(await asyncio.wait_for(asyncio.gather(*tasks), timeout=_LOCK_WAIT_TIMEOUT_SECONDS))
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        finally:
            if transaction.is_active:
                await transaction.rollback()


def _access_service(env: Env, engine: AsyncEngine) -> UserAccessService:
    return UserAccessService(
        engine=engine,
        permission_store=PermissionStore(engine),
        journal_preflight=lambda klass: preflight(klass, journal_file=env.journal_file, keyring=TEST_KEYRING),
        journal_flush=lambda: flush(engine, env.journal_file),
    )


def _status_service(env: Env, engine: AsyncEngine) -> UserStatusService:
    return UserStatusService(
        engine=engine,
        permission_store=PermissionStore(engine),
        journal_preflight=lambda klass: preflight(klass, journal_file=env.journal_file, keyring=TEST_KEYRING),
        journal_flush=lambda: flush(engine, env.journal_file),
    )


@pytest.fixture
async def second_engine(env: Env) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(env.settings.app_database_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_two_simultaneous_transfers_from_the_same_owner_have_one_winner(
    env: Env, second_engine: AsyncEngine
) -> None:
    owner_id, owner_session = await _user(env, "owner")
    admin_a, _ = await _user(env, "admin")
    admin_b, _ = await _user(env, "admin")
    second = OwnerTransferService(
        engine=second_engine,
        permission_store=PermissionStore(second_engine),
        journal_preflight=lambda klass: preflight(klass, journal_file=env.journal_file, keyring=TEST_KEYRING),
        journal_flush=lambda: flush(second_engine, env.journal_file),
    )

    # Las dos peticiones llegan a la fila del Owner con ella bloqueada por una tercera transaccion.
    first_result, second_result = await _race(
        env,
        [owner_id],
        lambda: _service(env).transfer(actor_id=owner_id, session_id=owner_session, target_id=admin_a),
        lambda: second.transfer(actor_id=owner_id, session_id=owner_session, target_id=admin_b),
    )

    # La que llego primero a la cola gana; la segunda revalida con la fila ya confirmada.
    assert first_result == OwnerTransferred()
    assert second_result == NotOwner()
    assert await _owner_count(env) == 1
    assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=owner_id) == "admin"
    assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=admin_a) == "owner"
    assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=admin_b) == "admin"
    assert await _scalar(env, "SELECT count(*) FROM audit_event WHERE action = 'owner.transfer'") == 1


@pytest.mark.parametrize("transfer_arrives_first", [True, False])
async def test_a_transfer_racing_a_demotion_of_its_target_leaves_one_coherent_state(
    env: Env, second_engine: AsyncEngine, transfer_arrives_first: bool
) -> None:
    owner_id, owner_session = await _user(env, "owner")
    admin_id, _ = await _user(env, "admin")

    def transfer() -> Any:
        return _service(env).transfer(actor_id=owner_id, session_id=owner_session, target_id=admin_id)

    def demote() -> Any:
        return _access_service(env, second_engine).change_role(
            actor_id=owner_id, session_id=owner_session, target_id=admin_id, new_role=Role.LISTENER
        )

    if transfer_arrives_first:
        transfer_result, demote_result = await _race(env, [owner_id, admin_id], transfer, demote)
    else:
        demote_result, transfer_result = await _race(env, [owner_id, admin_id], demote, transfer)

    assert await _owner_count(env) == 1
    transfers = await _scalar(env, "SELECT count(*) FROM audit_event WHERE action = 'owner.transfer'")
    demotions = await _scalar(env, "SELECT count(*) FROM audit_event WHERE action = 'users.role.change'")
    if transfer_arrives_first:
        # El traspaso confirma; el actor ya es Admin y no puede degradar a quien ahora es Owner.
        assert transfer_result == OwnerTransferred()
        assert demote_result == ActionDenied(REASON_TARGET_IS_OWNER)
        assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=admin_id) == "owner"
        assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=owner_id) == "admin"
        assert (transfers, demotions) == (1, 0)
    else:
        # La degradacion confirma; el traspaso ve a un Listener con la fila bloqueada.
        assert demote_result == AccessChanged(changed=True)
        assert transfer_result == TargetNotActiveAdmin()
        assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=admin_id) == "listener"
        assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=owner_id) == "owner"
        assert (transfers, demotions) == (0, 1)


@pytest.mark.parametrize("transfer_arrives_first", [True, False])
async def test_a_transfer_racing_the_disabling_of_its_target_leaves_one_coherent_state(
    env: Env, second_engine: AsyncEngine, transfer_arrives_first: bool
) -> None:
    owner_id, owner_session = await _user(env, "owner")
    admin_id, _ = await _user(env, "admin")

    def transfer() -> Any:
        return _service(env).transfer(actor_id=owner_id, session_id=owner_session, target_id=admin_id)

    def disable() -> Any:
        return _status_service(env, second_engine).disable(
            actor_id=owner_id, session_id=owner_session, target_id=admin_id
        )

    if transfer_arrives_first:
        transfer_result, disable_result = await _race(env, [owner_id, admin_id], transfer, disable)
    else:
        disable_result, transfer_result = await _race(env, [owner_id, admin_id], disable, transfer)

    assert await _owner_count(env) == 1
    transfers = await _scalar(env, "SELECT count(*) FROM audit_event WHERE action = 'owner.transfer'")
    disables = await _scalar(env, "SELECT count(*) FROM audit_event WHERE action = 'users.disable'")
    if transfer_arrives_first:
        assert transfer_result == OwnerTransferred()
        assert disable_result == ActionDenied(REASON_TARGET_IS_OWNER)
        assert await _scalar(env, "SELECT status FROM app_user WHERE id = :u", u=admin_id) == "active"
        assert (transfers, disables) == (1, 0)
    else:
        assert disable_result == StatusChanged()
        assert transfer_result == TargetNotActiveAdmin()
        assert await _scalar(env, "SELECT status FROM app_user WHERE id = :u", u=admin_id) == "disabled"
        assert await _scalar(env, "SELECT role FROM app_user WHERE id = :u", u=owner_id) == "owner"
        assert (transfers, disables) == (0, 1)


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
