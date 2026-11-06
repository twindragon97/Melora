"""`materialize_planned_in_background` (M23b S9c) contra PostgreSQL real y con el rol del worker.

ADR-0036 punto 15: el generador de mixes da de alta pistas con actor de sistema
y sin tope. Las filas ajenas se siembran con el propietario; lo probado corre
con `melora_worker`, que no puede leer `app_user` ni `track_artist`.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.entry import AuditAction
from melora.catalog.materialization import plan_materialization
from melora.catalog.search_result_materialization import materialize_planned_in_background
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.providers.catalog import SongDetails
from tests.integration.seed_playback import TABLAS_DE_CATALOGO
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_USERNAME_PREFIX = "s9c-"
_VIDEO_ID = "dQw4w9WgXcQ"
_CREATED = AuditAction.CATALOG_MIX_CANDIDATE_CREATED.value
_REUSED = AuditAction.CATALOG_MIX_CANDIDATE_REUSED.value
_SEARCH_ACTIONS = (
    AuditAction.CATALOG_SEARCH_RESULT_CONFIRMED.value,
    AuditAction.CATALOG_SEARCH_RESULT_REUSED.value,
)


async def _owner_run(settings: Settings, sql: str, params: dict[str, Any] | None = None):
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(sql), params or {})
            return [dict(row) for row in result.mappings()] if result.returns_rows else []
    finally:
        await engine.dispose()


async def _clean(settings: Settings) -> None:
    await _owner_run(settings, f"TRUNCATE audit_event, user_tombstone, security_journal_entry, {TABLAS_DE_CATALOGO}")
    await _owner_run(
        settings, "DELETE FROM app_user WHERE username LIKE :p", {"p": f"{_USERNAME_PREFIX}%"}
    )


@pytest.fixture(autouse=True)
async def _clean_database(test_db_env: Settings):
    await apply_migrations()
    await _clean(test_db_env)
    yield
    await _clean(test_db_env)


@pytest.fixture
async def worker_engine(test_db_env: Settings):
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


def _plan():
    return plan_materialization(
        SongDetails(
            video_id=_VIDEO_ID,
            title="Never Gonna Give You Up",
            author="Rick Astley",
            duration_s=213,
            video_type="MUSIC_VIDEO_TYPE_ATV",
            playability_status="OK",
            channel_id=None,
        )
    )


async def _audit_rows(settings: Settings) -> list[dict[str, Any]]:
    return await _owner_run(
        settings,
        "SELECT action, actor_kind, actor_user_id, resource_id FROM audit_event "
        "WHERE action <> 'audit.started' ORDER BY occurred_at",
    )


async def test_el_alta_de_fondo_crea_la_pista_y_audita_como_sistema(
    test_db_env: Settings, worker_engine
) -> None:
    async with worker_engine.begin() as connection:
        result = await materialize_planned_in_background(connection, _plan())

    assert result.kind == "created"
    tracks = await _owner_run(
        test_db_env,
        "SELECT t.id FROM track t JOIN track_recording r ON r.track_id = t.id "
        "WHERE r.video_id = :v",
        {"v": _VIDEO_ID},
    )
    assert [row["id"] for row in tracks] == [result.track_id]
    rows = await _audit_rows(test_db_env)
    assert [(r["action"], r["actor_kind"], r["actor_user_id"]) for r in rows] == [
        (_CREATED, "system", None)
    ]


async def test_el_alta_de_fondo_no_consulta_el_tope_de_nadie(
    test_db_env: Settings, worker_engine
) -> None:
    user_id = uuid.uuid4()
    await _owner_run(
        test_db_env,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
        "created_at, updated_at, subject_digest, digest_key_version) VALUES (:id, :u, :e, :u, "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)",
        {"id": user_id, "u": f"{_USERNAME_PREFIX}{user_id.hex[:12]}", "e": f"{user_id.hex}@x.test"},
    )
    # Un usuario con 500 clics de búsqueda en la ventana: muy por encima del tope de 100.
    await _owner_run(
        test_db_env,
        "INSERT INTO audit_event (id, occurred_at, action, outcome, actor_kind, actor_user_id, "
        "actor_display_name, actor_role_at_time, change_summary, retention_days_at_insert) "
        "SELECT gen_random_uuid(), now(), :a, 'succeeded', 'user', :u, 'x', 'listener', "
        "CAST('{}' AS jsonb), 730 FROM generate_series(1, 500)",
        {"a": _SEARCH_ACTIONS[0], "u": user_id},
    )

    async with worker_engine.begin() as connection:
        result = await materialize_planned_in_background(connection, _plan())

    assert result.kind == "created"
    counted = await _owner_run(
        test_db_env,
        "SELECT count(*) AS n FROM audit_event WHERE action = ANY(:a) AND actor_user_id IS NULL",
        {"a": list(_SEARCH_ACTIONS)},
    )
    assert counted[0]["n"] == 0


async def test_una_segunda_alta_del_mismo_video_reutiliza_la_pista(
    test_db_env: Settings, worker_engine
) -> None:
    async with worker_engine.begin() as connection:
        first = await materialize_planned_in_background(connection, _plan())
    async with worker_engine.begin() as connection:
        second = await materialize_planned_in_background(connection, _plan())

    assert (first.kind, second.kind) == ("created", "reused")
    assert second.track_id == first.track_id
    rows = await _audit_rows(test_db_env)
    assert [(r["action"], r["actor_kind"], r["actor_user_id"]) for r in rows] == [
        (_CREATED, "system", None),
        (_REUSED, "system", None),
    ]
