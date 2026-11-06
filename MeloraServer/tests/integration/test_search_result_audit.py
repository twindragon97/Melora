"""S16 contra PostgreSQL real: el recuento del tope diario y las dos escrituras.

El recuento y las escrituras corren con el rol de la aplicación; las filas
antiguas se siembran con el propietario, que es el único al que el disparador de
sello deja fijar `occurred_at`.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.entry import AuditAction
from melora.audit.search_result_audit import (
    SearchResultDailyCapReachedError,
    count_search_result_downloads,
    ensure_under_search_result_cap,
    record_search_result_confirmed,
    record_search_result_reused,
)
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_USERNAME_PREFIX = "s16-cap-"
_VIDEO_ID = "dQw4w9WgXcQ"
_NOW = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)

_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :username, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)
_INSERT_EVENT_SQL = text(
    "INSERT INTO audit_event ("
    "id, occurred_at, action, outcome, actor_kind, actor_user_id, actor_display_name, "
    "actor_role_at_time, change_summary, retention_days_at_insert"
    ") VALUES (:id, :occurred_at, :action, 'succeeded', 'user', :user_id, 'x', 'listener', "
    "CAST('{}' AS jsonb), 730)"
)

_CONFIRMED = AuditAction.CATALOG_SEARCH_RESULT_CONFIRMED.value
_REUSED = AuditAction.CATALOG_SEARCH_RESULT_REUSED.value


async def _owner_run(settings: Settings, sql: Any, params: dict[str, Any] | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text(sql) if isinstance(sql, str) else sql, params or {})
    finally:
        await engine.dispose()


async def _clean(settings: Settings) -> None:
    await _owner_run(settings, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    await _owner_run(
        settings,
        "DELETE FROM app_user WHERE username LIKE :prefix",
        {"prefix": f"{_USERNAME_PREFIX}%"},
    )


@pytest.fixture(autouse=True)
async def _clean_audit(test_db_env: Settings):
    await apply_migrations()
    await _clean(test_db_env)
    yield
    await _clean(test_db_env)


async def _make_user(settings: Settings) -> uuid.UUID:
    user_id = uuid.uuid4()
    username = f"{_USERNAME_PREFIX}{user_id.hex[:12]}"
    await _owner_run(
        settings,
        _INSERT_USER_SQL,
        {"id": user_id, "username": username, "email": f"{username}@example.test"},
    )
    return user_id


async def _seed_event(
    settings: Settings, user_id: uuid.UUID, action: str, occurred_at: datetime
) -> None:
    await _owner_run(
        settings,
        _INSERT_EVENT_SQL,
        {"id": uuid.uuid4(), "occurred_at": occurred_at, "action": action, "user_id": user_id},
    )


async def _count(settings: Settings, user_id: uuid.UUID) -> int:
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await count_search_result_downloads(connection, user_id, _NOW)
    finally:
        await engine.dispose()


async def test_cuenta_las_dos_acciones_solo_del_usuario_y_solo_las_de_24_horas(
    test_db_env: Settings,
) -> None:
    user = await _make_user(test_db_env)
    other = await _make_user(test_db_env)
    inside = _NOW - timedelta(hours=23, minutes=59, seconds=59)
    await _seed_event(test_db_env, user, _CONFIRMED, inside)
    await _seed_event(test_db_env, user, _REUSED, inside)
    await _seed_event(test_db_env, user, _REUSED, _NOW - timedelta(minutes=1))
    # Fuera de la ventana: 24 h y 1 s, y exactamente 24 h.
    await _seed_event(test_db_env, user, _CONFIRMED, _NOW - timedelta(hours=24, seconds=1))
    await _seed_event(test_db_env, user, _REUSED, _NOW - timedelta(hours=24))
    # De otro usuario, y de otra acción del mismo usuario.
    await _seed_event(test_db_env, other, _CONFIRMED, inside)
    await _seed_event(test_db_env, user, AuditAction.MATCHING_IDENTITY_ASSERTED.value, inside)

    assert await _count(test_db_env, user) == 3
    assert await _count(test_db_env, other) == 1


async def test_cada_accion_cuenta_por_separado(test_db_env: Settings) -> None:
    only_confirmed = await _make_user(test_db_env)
    only_reused = await _make_user(test_db_env)
    await _seed_event(test_db_env, only_confirmed, _CONFIRMED, _NOW - timedelta(hours=1))
    await _seed_event(test_db_env, only_reused, _REUSED, _NOW - timedelta(hours=1))

    assert await _count(test_db_env, only_confirmed) == 1
    assert await _count(test_db_env, only_reused) == 1


async def test_el_tope_se_alcanza_con_la_suma_de_las_dos(test_db_env: Settings) -> None:
    user = await _make_user(test_db_env)
    await _seed_event(test_db_env, user, _CONFIRMED, _NOW - timedelta(hours=1))
    await _seed_event(test_db_env, user, _REUSED, _NOW - timedelta(hours=1))

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await ensure_under_search_result_cap(connection, user, _NOW, limit=3)
            with pytest.raises(SearchResultDailyCapReachedError) as raised:
                await ensure_under_search_result_cap(connection, user, _NOW, limit=2)
    finally:
        await engine.dispose()
    assert raised.value.limit == 2


async def test_las_escrituras_van_en_la_transaccion_del_llamador(test_db_env: Settings) -> None:
    user = await _make_user(test_db_env)
    session_id, track_id = uuid.uuid4(), uuid.uuid4()
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        # Un rollback del llamador deshace las dos entradas.
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await record_search_result_confirmed(
                connection, user_id=user, session_id=session_id, track_id=track_id,
                video_id=_VIDEO_ID,
            )
            await record_search_result_reused(
                connection, user_id=user, session_id=session_id, track_id=track_id,
                video_id=_VIDEO_ID,
            )
            assert await count_search_result_downloads(connection, user, datetime.now(timezone.utc)) == 2
            await transaction.rollback()
        assert await _rows(test_db_env) == []

        # Un commit del llamador las deja con actor, recurso y video_id.
        async with engine.connect() as connection:
            async with connection.begin():
                await record_search_result_confirmed(
                    connection, user_id=user, session_id=session_id, track_id=track_id,
                    video_id=_VIDEO_ID,
                )
                await record_search_result_reused(
                    connection, user_id=user, session_id=session_id, track_id=track_id,
                    video_id=_VIDEO_ID,
                )
    finally:
        await engine.dispose()

    rows = [row for row in await _rows(test_db_env) if row["action"] != "audit.started"]
    assert sorted(row["action"] for row in rows) == [_CONFIRMED, _REUSED]
    for row in rows:
        assert row["actor_user_id"] == user
        assert row["actor_session_id"] == session_id
        assert row["resource_type"] == "track"
        assert row["resource_id"] == str(track_id)
        summary = row["change_summary"]
        assert (json.loads(summary) if isinstance(summary, str) else summary) == {
            "video_id": _VIDEO_ID
        }


async def _rows(settings: Settings) -> list[dict[str, Any]]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT * FROM audit_event WHERE action <> 'audit.started'")
            )
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()
