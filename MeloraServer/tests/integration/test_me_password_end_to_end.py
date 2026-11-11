"""`POST /api/v1/me/password` por la app HTTP real contra `melora_ci` (M24a-1a, item I3).

Spec `docs/specifications/m24a-users.md` §1.7: contrasena actual erronea -> 403 sin tocar nada; exito -> 204,
las DEMAS sesiones (y sus familias de refresh) revocadas con `password_changed`, la actual intacta y con
`reauth_at`, auditoria y linea espejo del diario; B1: con el diario no escribible el cambio ocurre igual, la linea
queda sin anexar, la alarma de salud salta y tras reparar el vaciado la anexa.

Los directorios del diario y del checkpoint NUNCA son los de produccion: se desvian a `tmp_path`. El contador del
diario no puede bajar (0057), asi que se parte de su valor actual (`base`) y se siembra el fichero con una linea
`journal_initialized` en esa generacion, como hace `test_security_journal_concurrency.py`.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.login import generate_access_token, hash_access_token
from melora.identity.passwords import Argon2PasswordHasher, PasswordHashingSettings
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.startup import initialize_journal, read_mirror_state
from melora.platform.security_journal.writer import flush, journal_path
from tests.integration.test_owner_bootstrap import _truncate_identity_tables
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_KEYRING

_PASSWORD_PATH = "/api/v1/me/password"
_LOGIN_PATH = "/api/v1/auth/login"
_STATUS_PATH = "/api/v1/admin/status/security-journal"
_USERNAME_PREFIX = "m24i3-"
_OLD_PASSWORD = "correct-horse-battery-9"
_NEW_PASSWORD = "another-long-passphrase-42"
_WRONG_PASSWORD = "definitely-the-wrong-one-7"
_HASHER = Argon2PasswordHasher(
    PasswordHashingSettings(memory_kib=19456, time_cost=2, parallelism=1, max_concurrency=4)
)
_OLD_HASH = _HASHER.hash_sync(_OLD_PASSWORD)

_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :username, :password_hash, :role, 'active', now(), now(), "
    f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)
_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at, expires_at, absolute_expires_at) "
    "VALUES (:id, :user_id, :access_token_hash, now() + interval '15 minutes', "
    "'m24i3-test', 'unknown', false, now(), now(), now() + interval '1 day', '2999-01-01T00:00:00Z')"
)
_INSERT_REFRESH_SQL = text(
    "INSERT INTO refresh_token (id, session_id, token_hash, status, created_at, expires_at) "
    "VALUES (:id, :session_id, :token_hash, 'active', now(), now() + interval '90 days')"
)


@dataclass(frozen=True)
class _Account:
    user_id: uuid.UUID
    username: str
    session_id: uuid.UUID
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass
class _Env:
    settings: Settings
    owner_engine: AsyncEngine
    app_engine: AsyncEngine
    journal_directory: Path
    unwritable_directory: Path
    base: int
    directory_in_use: Path


async def _reset_tables(settings: Settings) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE user_tombstone, security_journal_entry, audit_event"))
    finally:
        await engine.dispose()
    await _truncate_identity_tables(settings)


@pytest.fixture
async def env(test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    await apply_migrations()
    await _reset_tables(test_db_env)
    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        if (await read_mirror_state(app_engine)).generation == 0:
            await initialize_journal(app_engine)
            async with owner_engine.begin() as connection:
                await connection.execute(text("TRUNCATE security_journal_entry"))
        state = await read_mirror_state(app_engine)
        assert state.generation > 0

        journal_directory = tmp_path / "journal"
        journal_directory.mkdir()
        checkpoint_directory = tmp_path / "checkpoint"
        checkpoint_directory.mkdir()
        # Un directorio cuyo padre es un fichero normal: el diario no se puede abrir ni crear.
        blocker = tmp_path / "blocker"
        blocker.write_bytes(b"x")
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
        journal_path(journal_directory).write_bytes((seed + "\n").encode("utf-8"))  # bytes: sin CRLF

        environment = _Env(
            test_db_env,
            owner_engine,
            app_engine,
            journal_directory,
            blocker / "journal",
            state.generation,
            journal_directory,
        )
        monkeypatch.setattr(
            "melora.interfaces.http.app.security_journal_directory", lambda: environment.directory_in_use
        )
        monkeypatch.setattr(
            "melora.platform.security_journal.startup.security_journal_checkpoint_directory",
            lambda: checkpoint_directory,
        )
        yield environment
    finally:
        await app_engine.dispose()
        await owner_engine.dispose()
        await _reset_tables(test_db_env)


@pytest.fixture
async def client(env: _Env):
    application = create_app(settings=env.settings, keyring=TEST_KEYRING)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application, client=("127.0.0.1", 50000)),
            base_url="http://testserver",
        ) as http_client:
            yield http_client
    finally:
        await application.state.login_service.aclose()
        # ASGITransport no ejecuta el lifespan: sin esto, la tarea del AdminAccountHub
        # sigue leyendo cuando llega el TRUNCATE del siguiente test (deadlock, §48m.6).
        hubs = application.state.realtime.hubs
        if hubs is not None:
            await hubs.shutdown()


async def _fetch(env: _Env, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    async with env.owner_engine.connect() as connection:
        result = await connection.execute(text(sql), params)
        rows = [dict(row) for row in result.mappings()]
        await connection.rollback()
    return rows


async def _insert_session(env: _Env, user_id: uuid.UUID, *, with_refresh: bool) -> tuple[uuid.UUID, str, uuid.UUID | None]:
    session_id = uuid.uuid4()
    token = generate_access_token()
    refresh_id = uuid.uuid4() if with_refresh else None
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            _INSERT_SESSION_SQL,
            {"id": session_id, "user_id": user_id, "access_token_hash": hash_access_token(token)},
        )
        if refresh_id is not None:
            await connection.execute(
                _INSERT_REFRESH_SQL,
                {"id": refresh_id, "session_id": session_id, "token_hash": os.urandom(32)},
            )
    return session_id, token, refresh_id


async def _account(env: _Env, role: str = "owner") -> _Account:
    user_id = uuid.uuid4()
    username = f"{_USERNAME_PREFIX}{user_id.hex[:12]}"
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            _INSERT_USER_SQL,
            {
                "id": user_id,
                "username": username,
                "email": f"{username}@example.test",
                "password_hash": _OLD_HASH,
                "role": role,
            },
        )
    session_id, token, _ = await _insert_session(env, user_id, with_refresh=False)
    return _Account(user_id, username, session_id, token)


async def _session_row(env: _Env, session_id: uuid.UUID) -> dict[str, Any]:
    return (
        await _fetch(
            env,
            "SELECT revoked_at, revoke_reason, reauth_at FROM session WHERE id = :id",
            {"id": session_id},
        )
    )[0]


async def _refresh_row(env: _Env, refresh_id: uuid.UUID) -> dict[str, Any]:
    return (
        await _fetch(
            env,
            "SELECT status, revoke_reason FROM refresh_token WHERE id = :id",
            {"id": refresh_id},
        )
    )[0]


async def _login(client: httpx.AsyncClient, username: str, password: str) -> int:
    response = await client.post(
        _LOGIN_PATH, json={"username": username, "password": password, "remember_device": False}
    )
    return response.status_code


async def _mirror_rows(env: _Env, user_id: uuid.UUID) -> list[dict[str, Any]]:
    return await _fetch(
        env,
        "SELECT e.generation, e.kind, e.journaled_at FROM security_journal_entry e "
        "JOIN app_user u ON u.subject_digest = e.subject_digest WHERE u.id = :id "
        "AND e.kind = 'credential_changed' ORDER BY e.generation",
        {"id": user_id},
    )


async def _audit_count(env: _Env) -> int:
    rows = await _fetch(
        env, "SELECT count(*) AS n FROM audit_event WHERE action = 'users.password.changed'", {}
    )
    return int(rows[0]["n"])


async def test_success_revokes_other_sessions_and_keeps_the_current_one(env: _Env, client) -> None:
    me = await _account(env)
    other_session, _, other_refresh = await _insert_session(env, me.user_id, with_refresh=True)
    bystander = await _account(env, "listener")
    _, _, bystander_refresh = await _insert_session(env, bystander.user_id, with_refresh=True)
    assert other_refresh is not None and bystander_refresh is not None

    response = await client.post(
        _PASSWORD_PATH,
        headers=me.headers,
        json={"current_password": _OLD_PASSWORD, "new_password": _NEW_PASSWORD},
    )

    assert response.status_code == 204, response.text
    current = await _session_row(env, me.session_id)
    assert current["revoked_at"] is None
    assert current["revoke_reason"] is None
    assert current["reauth_at"] is not None
    other = await _session_row(env, other_session)
    assert other["revoked_at"] is not None
    assert other["revoke_reason"] == "password_changed"
    family = await _refresh_row(env, other_refresh)
    assert family["status"] == "revoked"
    assert family["revoke_reason"] == "password_changed"
    # Otro usuario: ni sesion ni familia tocadas.
    untouched = await _session_row(env, bystander.session_id)
    assert untouched["revoked_at"] is None and untouched["revoke_reason"] is None
    assert (await _refresh_row(env, bystander_refresh))["status"] == "active"

    assert await _audit_count(env) == 1
    mirror = await _mirror_rows(env, me.user_id)
    assert len(mirror) == 1
    assert mirror[0]["generation"] > env.base
    assert mirror[0]["journaled_at"] is not None  # diario escribible: el vaciado la anexo
    assert await _mirror_rows(env, bystander.user_id) == []

    assert await _login(client, me.username, _OLD_PASSWORD) == 401
    assert await _login(client, me.username, _NEW_PASSWORD) == 200


async def test_wrong_current_password_is_403_and_changes_nothing(env: _Env, client) -> None:
    me = await _account(env)
    other_session, _, other_refresh = await _insert_session(env, me.user_id, with_refresh=True)
    assert other_refresh is not None

    response = await client.post(
        _PASSWORD_PATH,
        headers=me.headers,
        json={"current_password": _WRONG_PASSWORD, "new_password": _NEW_PASSWORD},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "auth.invalid_current_password"
    assert (await _session_row(env, other_session))["revoked_at"] is None
    assert (await _refresh_row(env, other_refresh))["status"] == "active"
    current = await _session_row(env, me.session_id)
    assert current["revoked_at"] is None and current["reauth_at"] is None
    assert await _audit_count(env) == 0
    assert await _mirror_rows(env, me.user_id) == []
    assert await _login(client, me.username, _OLD_PASSWORD) == 200


async def test_unwritable_journal_still_changes_password_and_flush_recovers(env: _Env, client) -> None:
    me = await _account(env)
    env.directory_in_use = env.unwritable_directory

    response = await client.post(
        _PASSWORD_PATH,
        headers=me.headers,
        json={"current_password": _OLD_PASSWORD, "new_password": _NEW_PASSWORD},
    )

    assert response.status_code == 204, response.text
    assert await _login(client, me.username, _NEW_PASSWORD) == 200
    mirror = await _mirror_rows(env, me.user_id)
    assert len(mirror) == 1
    assert mirror[0]["journaled_at"] is None
    status = await client.get(_STATUS_PATH, headers=me.headers)
    assert status.status_code == 200, status.text
    assert status.json()["alarm"] is True
    assert status.json()["is_writable"] is False
    assert status.json()["pending_lines"] >= 1

    env.directory_in_use = env.journal_directory
    appended = await flush(env.app_engine, journal_path(env.journal_directory))

    assert appended >= 1
    assert (await _mirror_rows(env, me.user_id))[0]["journaled_at"] is not None
    healthy = await client.get(_STATUS_PATH, headers=me.headers)
    assert healthy.json()["is_writable"] is True
    assert healthy.json()["pending_lines"] == 0
