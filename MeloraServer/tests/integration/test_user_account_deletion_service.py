"""`UserDeletionService` contra la `melora_ci` real y con el motor de `melora_app` (M24a-5 I1).

Las pruebas unitarias del servicio usan dobles; aqui se recorre el camino de produccion: el motor de
`settings.app_database_url`, el `PermissionStore` real, el actor `user` con sesion (A2) y los GRANT de 0065.
La funcion SQL, la consola y los ataques ya tienen sus propios ficheros y no se repiten.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.account_events_notify import ACCOUNT_EVENTS_CHANNEL, EVENT_SESSION_REVOKED
from melora.identity.permission_store import PermissionStore
from melora.identity.user_account_deletion import (
    ActionDenied,
    DeletionRefused,
    JournalUnavailable,
    UserDeleted,
    UserDeletionService,
)
from melora.platform.config import Settings
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.startup import read_mirror_state
from melora.platform.security_journal.writer import flush, journal_path, preflight
from tests.integration.seed_playback import insertar_pista
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_KEYRING

_PREFIX = "svcdel-"
_PASSWORD_HASH = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"

_INSERT_USER = text(
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, created_at, "
    "updated_at, subject_digest, digest_key_version) VALUES (:id, :username, :username || '@x.test', "
    ":username, :hash, :role, 'active', now(), now(), "
    f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)
_INSERT_SESSION = text(
    "INSERT INTO session (id, user_id, access_token_hash, access_token_expires_at, device_name, platform, "
    "remember_device, created_at, last_seen_at, expires_at, absolute_expires_at) VALUES (:id, :user_id, "
    ":hash, now() + interval '15 minutes', 'Test device', 'unknown', false, now(), now(), "
    "now() + interval '1 day', '2999-01-01T00:00:00Z')"
)


@dataclass
class Env:
    settings: Settings
    owner_engine: AsyncEngine
    app_engine: AsyncEngine
    journal_file: Path
    track_ids: list[uuid.UUID]


async def _wipe(settings: Settings, track_ids: list[uuid.UUID]) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE audit_event, user_tombstone, security_journal_entry"))
            await connection.execute(text("DELETE FROM keyring_check"))
            await connection.execute(text("DELETE FROM playlist WHERE name = 'svcdel'"))
            await connection.execute(
                text("DELETE FROM app_user WHERE username LIKE :p"), {"p": _PREFIX + "%"}
            )
            if track_ids:
                params = {"t": track_ids}
                artists = (
                    await connection.execute(
                        text("SELECT primary_artist_id FROM track WHERE id = ANY(:t)"), params
                    )
                ).scalars().all()
                await connection.execute(text("DELETE FROM listen WHERE track_id = ANY(:t)"), params)
                await connection.execute(text("DELETE FROM track_like WHERE track_id = ANY(:t)"), params)
                await connection.execute(text("DELETE FROM track WHERE id = ANY(:t)"), params)
                await connection.execute(text("DELETE FROM artist WHERE id = ANY(:a)"), {"a": list(artists)})
    finally:
        await engine.dispose()


@pytest.fixture
async def env(test_db_env: Settings, tmp_path: Path) -> AsyncIterator[Env]:
    await apply_migrations()
    await _wipe(test_db_env, [])
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    journal_file = journal_path(tmp_path)
    state = await read_mirror_state(owner_engine)
    if state.generation > 0:
        # La cola del fichero ha de concordar con el espejo (como en test_owner_break_glass_journal_db).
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
    environment = Env(test_db_env, owner_engine, app_engine, journal_file, [])
    try:
        yield environment
    finally:
        await owner_engine.dispose()
        await app_engine.dispose()
        await _wipe(test_db_env, environment.track_ids)


async def _execute(env: Env, sql: Any, params: dict[str, Any]) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(sql if not isinstance(sql, str) else text(sql), params)


async def _scalar(env: Env, sql: str, **params: Any) -> Any:
    async with env.owner_engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar_one()


async def _user(env: Env, role: str) -> tuple[uuid.UUID, uuid.UUID]:
    """Un usuario con una sesion viva. Devuelve (user_id, session_id)."""
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    await _execute(
        env, _INSERT_USER,
        {"id": user_id, "username": _PREFIX + user_id.hex[:12], "role": role, "hash": _PASSWORD_HASH},
    )
    await _execute(env, _INSERT_SESSION, {"id": session_id, "user_id": user_id, "hash": os.urandom(32)})
    return user_id, session_id


async def _private_state(env: Env, user_id: uuid.UUID) -> None:
    async with env.owner_engine.begin() as connection:
        track_id = await insertar_pista(connection)
        env.track_ids.append(track_id)
        await connection.execute(
            text("INSERT INTO playlist (id, user_id, name) VALUES (:id, :u, 'svcdel')"),
            {"id": uuid.uuid4(), "u": user_id},
        )
        await connection.execute(
            text("INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)"), {"u": user_id, "t": track_id}
        )
        await connection.execute(
            text(
                "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, played_ms, "
                "duration_ms, context_kind, context_album_id, context_artist_id, context_genre) "
                "VALUES (:id, :u, :c, :t, now(), 200000, 200000, 'search', NULL, NULL, NULL)"
            ),
            {"id": uuid.uuid4(), "u": user_id, "c": uuid.uuid4(), "t": track_id},
        )


def _service(
    env: Env,
    *,
    preflight_check: Callable[[Any], Exception | None] | None = None,
    flush_journal: Callable[[], Any] | None = None,
) -> UserDeletionService:
    async def real_flush() -> int:
        return await flush(env.app_engine, env.journal_file)

    return UserDeletionService(
        engine=env.app_engine,
        permission_store=PermissionStore(env.app_engine),
        journal_preflight=preflight_check
        or (lambda klass: preflight(klass, journal_file=env.journal_file, keyring=TEST_KEYRING)),
        journal_flush=flush_journal or real_flush,
    )


async def _snapshot(env: Env, target_id: uuid.UUID) -> dict[str, int]:
    return {
        "user": await _scalar(env, "SELECT count(*) FROM app_user WHERE id = :u", u=target_id),
        "sessions": await _scalar(env, "SELECT count(*) FROM session WHERE user_id = :u", u=target_id),
        "tombstones": await _scalar(env, "SELECT count(*) FROM user_tombstone"),
        "audit": await _scalar(env, "SELECT count(*) FROM audit_event"),
    }


def _journal_kinds(env: Env) -> list[str]:
    if not env.journal_file.exists():
        return []
    raw = env.journal_file.read_bytes().decode("utf-8")
    return [json.loads(line)["kind"] for line in raw.split("\n") if line]


async def test_the_owner_deletes_a_listener_end_to_end_with_the_app_role(env: Env) -> None:
    owner_id, owner_session = await _user(env, "owner")
    listener_id, listener_session = await _user(env, "listener")
    await _private_state(env, listener_id)

    received: list[dict[str, Any]] = []
    arrived = asyncio.Event()

    def on_notify(_connection: Any, _pid: int, _channel: str, payload: str) -> None:
        received.append(json.loads(payload))
        arrived.set()

    listening = await env.owner_engine.connect()
    try:
        driver_connection = (await listening.get_raw_connection()).driver_connection
        await driver_connection.add_listener(ACCOUNT_EVENTS_CHANNEL, on_notify)
        try:
            result = await _service(env).delete(
                actor_id=owner_id, session_id=owner_session, target_id=listener_id
            )
            async with asyncio.timeout(5):
                while not any(event.get("session_id") == str(listener_session) for event in received):
                    arrived.clear()
                    await arrived.wait()
        finally:
            await driver_connection.remove_listener(ACCOUNT_EVENTS_CHANNEL, on_notify)
    finally:
        await listening.close()

    assert result == UserDeleted()
    assert await _scalar(env, "SELECT count(*) FROM app_user WHERE id = :u", u=listener_id) == 0
    for table in ("session", "playlist", "track_like", "listen"):
        assert await _scalar(env, f"SELECT count(*) FROM {table} WHERE user_id = :u", u=listener_id) == 0
    assert await _scalar(env, "SELECT count(*) FROM user_tombstone") == 1
    assert await _scalar(env, "SELECT count(*) FROM app_user WHERE id = :u", u=owner_id) == 1

    async with env.owner_engine.connect() as connection:
        rows = (
            await connection.execute(text("SELECT * FROM audit_event WHERE action = 'users.delete'"))
        ).mappings().all()
    (row,) = rows
    assert row["actor_kind"] == "user"
    assert row["actor_user_id"] == owner_id
    assert row["actor_session_id"] == owner_session
    assert row["target_user_id"] is None
    assert row["target_display_name"] is None
    assert row["target_pseudonym"] is not None

    (event,) = [e for e in received if e.get("session_id") == str(listener_session)]
    assert event["type"] == EVENT_SESSION_REVOKED
    assert event["reason_code"] == "account_deleted"
    assert event["user_id"] == str(listener_id)


async def test_the_journal_file_gets_a_user_deleted_line_after_the_deletion(env: Env) -> None:
    owner_id, owner_session = await _user(env, "owner")
    listener_id, _ = await _user(env, "listener")

    result = await _service(env).delete(actor_id=owner_id, session_id=owner_session, target_id=listener_id)

    assert result == UserDeleted()
    assert _journal_kinds(env).count("user_deleted") == 1
    assert await _scalar(
        env, "SELECT count(*) FROM security_journal_entry WHERE kind = 'user_deleted' AND journaled_at IS NULL"
    ) == 0


async def test_a_failing_journal_preflight_changes_nothing(env: Env) -> None:
    owner_id, owner_session = await _user(env, "owner")
    listener_id, _ = await _user(env, "listener")
    await _private_state(env, listener_id)
    before = await _snapshot(env, listener_id)

    service = _service(env, preflight_check=lambda _klass: RuntimeError("diario caido"))
    result = await service.delete(actor_id=owner_id, session_id=owner_session, target_id=listener_id)

    assert result == JournalUnavailable()
    assert await _snapshot(env, listener_id) == before
    assert _journal_kinds(env) == [] or "user_deleted" not in _journal_kinds(env)


async def test_an_admin_cannot_delete_another_admin(env: Env) -> None:
    admin_id, admin_session = await _user(env, "admin")
    other_admin_id, _ = await _user(env, "admin")
    before = await _snapshot(env, other_admin_id)

    result = await _service(env).delete(actor_id=admin_id, session_id=admin_session, target_id=other_admin_id)

    assert isinstance(result, ActionDenied)
    assert await _snapshot(env, other_admin_id) == before
    assert before["audit"] == 0


async def test_nobody_deletes_themselves(env: Env) -> None:
    owner_id, owner_session = await _user(env, "owner")
    before = await _snapshot(env, owner_id)

    result = await _service(env).delete(actor_id=owner_id, session_id=owner_session, target_id=owner_id)

    assert isinstance(result, ActionDenied)
    assert await _snapshot(env, owner_id) == before
    assert before["audit"] == 0


async def test_an_admin_without_users_delete_is_denied(env: Env) -> None:
    admin_id, admin_session = await _user(env, "admin")
    listener_id, _ = await _user(env, "listener")
    await _execute(
        env,
        "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
        "VALUES (:u, 'users.delete', false, now())",
        {"u": admin_id},
    )
    before = await _snapshot(env, listener_id)

    result = await _service(env).delete(actor_id=admin_id, session_id=admin_session, target_id=listener_id)

    assert isinstance(result, ActionDenied)
    assert await _snapshot(env, listener_id) == before
    assert before["audit"] == 0


async def test_an_integrity_refusal_from_the_function_is_reported_and_leaves_the_user_intact(
    env: Env,
) -> None:
    owner_id, owner_session = await _user(env, "owner")
    listener_id, _ = await _user(env, "listener")
    await _execute(
        env,
        "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
        "SELECT gen_random_uuid(), subject_digest, digest_key_version, "
        "'deleted-user:01ARZ3NDEKTSV4RRFFQ69G5FAA', now() FROM app_user WHERE id = :u",
        {"u": listener_id},
    )

    result = await _service(env).delete(actor_id=owner_id, session_id=owner_session, target_id=listener_id)

    assert result == DeletionRefused("ME011")
    assert await _scalar(env, "SELECT count(*) FROM app_user WHERE id = :u", u=listener_id) == 1
    assert await _scalar(env, "SELECT count(*) FROM user_tombstone") == 1
    assert await _scalar(env, "SELECT count(*) FROM audit_event WHERE action = 'users.delete'") == 0
    assert await _scalar(env, "SELECT count(*) FROM audit_event WHERE target_pseudonym IS NOT NULL") == 0
