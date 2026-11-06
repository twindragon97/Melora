"""La purga por retención (ADR-0006 §13.5) contra PostgreSQL real, **como
`melora_worker`**: el rol que la ejecuta y que no tiene `SELECT` sobre
`audit_event`. Esa restricción es lo que obliga a que la purga sea una función
`SECURITY DEFINER`, y solo ejecutándola con ese rol se prueba que funciona.

Las filas de partida las inserta el propietario del esquema, que está exento
del sello de `occurred_at` (migración `0007`) y puede por tanto fabricar
entradas antiguas.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit import retention
from melora.audit.retention import purge_expired_entries
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

_INSUFFICIENT_PRIVILEGE = "42501"
_DEFAULT_RETENTION_DAYS = 730

_INSERT_EVENT_SQL = text(
    "INSERT INTO audit_event (id, occurred_at, action, outcome, actor_kind, actor_user_id, "
    "target_user_id, change_summary, retention_days_at_insert) "
    "VALUES (:id, :occurred_at, :action, 'succeeded', :actor_kind, :actor_user_id, "
    ":target_user_id, CAST(:change_summary AS jsonb), :retention_days)"
)


@pytest.fixture(autouse=True)
async def _clean_audit(test_db_env: Settings):
    await apply_migrations()
    await _reset(test_db_env)
    yield
    await _reset(test_db_env)


async def _reset(settings: Settings) -> None:
    await _owner_execute(settings, "TRUNCATE audit_event")
    await _owner_execute(
        settings,
        "UPDATE audit_retention_setting SET retention_days = :days",
        {"days": _DEFAULT_RETENTION_DAYS},
    )


@pytest.fixture
async def worker_engine(test_db_env: Settings):
    engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


async def _owner_execute(settings: Settings, sql: str, params: dict[str, Any] | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _remaining(settings: Settings) -> list[dict[str, Any]]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT * FROM audit_event ORDER BY occurred_at, id")
            )
            return [dict(row) for row in result.mappings()]
    finally:
        await engine.dispose()


def _days_ago(days: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


async def _insert_event(
    settings: Settings,
    *,
    age_days: float,
    retention_days: int = _DEFAULT_RETENTION_DAYS,
    action: str = "auth.session.revoked",
    actor_user_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, datetime]:
    event_id = uuid.uuid4()
    occurred_at = _days_ago(age_days)
    await _owner_execute(
        settings,
        _INSERT_EVENT_SQL.text,
        {
            "id": event_id,
            "occurred_at": occurred_at,
            "action": action,
            "actor_kind": "user" if actor_user_id else "system",
            "actor_user_id": actor_user_id,
            "target_user_id": None,
            "change_summary": "{}",
            "retention_days": retention_days,
        },
    )
    return event_id, occurred_at


async def _insert_user(settings: Settings) -> uuid.UUID:
    user_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
        "created_at, updated_at, subject_digest, digest_key_version) "
        "VALUES (:id, :username, :email, 'Purge Test', "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), "
        "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {"id": user_id, "username": f"audit-purge-{user_id.hex[:12]}", "email": f"{user_id.hex}@test.invalid"},
    )
    return user_id


async def _purged_entries(settings: Settings) -> list[dict[str, Any]]:
    return [row for row in await _remaining(settings) if row["action"] == "audit.retention.purged"]


# ---------------------------------------------------------------------------


async def test_the_purge_deletes_only_expired_rows_and_writes_one_summary(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    expired_ids = [(await _insert_event(test_db_env, age_days=800 + i))[0] for i in range(3)]
    fresh_id, _ = await _insert_event(test_db_env, age_days=10)
    # Caduca por la retencion copiada en la fila, no por la del ajuste: 800 dias
    # con 1000 de retencion al escribirla no ha caducado.
    long_lived_id, _ = await _insert_event(test_db_env, age_days=800, retention_days=1000)

    result = await purge_expired_entries(worker_engine)

    assert result.deleted_count == 3
    remaining_ids = {row["id"] for row in await _remaining(test_db_env)}
    assert not remaining_ids & set(expired_ids)
    assert {fresh_id, long_lived_id} <= remaining_ids

    summaries = await _purged_entries(test_db_env)
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary["outcome"] == "succeeded"
    assert summary["actor_kind"] == "system"
    assert summary["change_summary"]["deleted_count"] == 3
    assert summary["change_summary"]["oldest_occurred_at"] < summary["change_summary"]["newest_occurred_at"]


async def test_the_summary_carries_the_date_interval_and_no_identity(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    user_id = await _insert_user(test_db_env)
    _, oldest = await _insert_event(test_db_env, age_days=900, actor_user_id=user_id)
    _, newest = await _insert_event(test_db_env, age_days=750, actor_user_id=user_id)

    result = await purge_expired_entries(worker_engine)

    assert (result.oldest_occurred_at, result.newest_occurred_at) == (oldest, newest)
    summary = (await _purged_entries(test_db_env))[0]
    assert datetime.fromisoformat(summary["change_summary"]["oldest_occurred_at"]) == oldest
    assert datetime.fromisoformat(summary["change_summary"]["newest_occurred_at"]) == newest
    # Sin identidades: ni en las columnas de usuario ni en ningun sitio del resumen.
    for column in ("actor_user_id", "target_user_id", "actor_display_name", "actor_pseudonym"):
        assert summary[column] is None
    assert str(user_id) not in json.dumps(summary, default=str)
    await _owner_execute(test_db_env, "TRUNCATE audit_event")
    await _owner_execute(test_db_env, "DELETE FROM app_user WHERE id = :id", {"id": user_id})


async def test_running_the_purge_twice_is_safe_and_the_second_writes_nothing(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    await _insert_event(test_db_env, age_days=800)
    await _insert_event(test_db_env, age_days=10)

    first = await purge_expired_entries(worker_engine)
    snapshot = await _remaining(test_db_env)
    second = await purge_expired_entries(worker_engine)

    assert first.deleted_count == 1
    assert second.deleted_count == 0
    assert await _remaining(test_db_env) == snapshot
    assert len(await _purged_entries(test_db_env)) == 1


async def test_a_purge_with_nothing_to_purge_leaves_no_trace(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    await _insert_event(test_db_env, age_days=10)

    result = await purge_expired_entries(worker_engine)

    assert result.deleted_count == 0
    assert await _purged_entries(test_db_env) == []


@pytest.mark.parametrize(
    ("expired_rows", "batch_size"), [(5, 2), (4, 2), (3, 100), (1, 1)]
)
async def test_batches_add_up_to_one_summary(
    test_db_env: Settings, worker_engine: AsyncEngine, expired_rows: int, batch_size: int
) -> None:
    for index in range(expired_rows):
        await _insert_event(test_db_env, age_days=800 + index)
    await _insert_event(test_db_env, age_days=1)

    result = await purge_expired_entries(worker_engine, batch_size=batch_size)

    assert result.deleted_count == expired_rows
    summaries = await _purged_entries(test_db_env)
    assert len(summaries) == 1
    assert summaries[0]["change_summary"]["deleted_count"] == expired_rows
    # La fresca y el `audit.started` que escribio el propio resumen; ninguna caducada.
    assert len(await _remaining(test_db_env)) == 3


async def test_an_interrupted_purge_deletes_nothing_and_a_rerun_completes(
    test_db_env: Settings, worker_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un borrado sin rastro no existe: si el resumen no se puede escribir, la
    transaccion entera se deshace, lotes ya ejecutados incluidos.
    """
    expired_ids = [(await _insert_event(test_db_env, age_days=800 + i))[0] for i in range(5)]

    async def summary_write_fails(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("el proceso murio aqui")

    monkeypatch.setattr(retention, "record", summary_write_fails)
    with pytest.raises(RuntimeError):
        await purge_expired_entries(worker_engine, batch_size=2)

    assert {row["id"] for row in await _remaining(test_db_env)} == set(expired_ids)
    assert await _purged_entries(test_db_env) == []

    monkeypatch.undo()
    result = await purge_expired_entries(worker_engine, batch_size=2)

    assert result.deleted_count == 5
    assert len(await _purged_entries(test_db_env)) == 1


async def test_two_concurrent_purges_do_not_double_count(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    for index in range(20):
        await _insert_event(test_db_env, age_days=800 + index)

    results = await asyncio.gather(
        purge_expired_entries(worker_engine, batch_size=3),
        purge_expired_entries(worker_engine, batch_size=3),
    )

    assert sum(result.deleted_count for result in results) == 20
    recorded = [entry["change_summary"]["deleted_count"] for entry in await _purged_entries(test_db_env)]
    assert sum(recorded) == 20
    assert [row for row in await _remaining(test_db_env) if row["action"] == "auth.session.revoked"] == []


async def test_shortening_the_retention_setting_does_not_shorten_existing_entries(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    """§13.5: caduca con `max(retention_days_at_insert, audit.retention_days)`."""
    kept_id, _ = await _insert_event(test_db_env, age_days=300, retention_days=730)
    await _owner_execute(test_db_env, "UPDATE audit_retention_setting SET retention_days = 180")

    result = await purge_expired_entries(worker_engine)

    assert result.deleted_count == 0
    assert kept_id in {row["id"] for row in await _remaining(test_db_env)}


async def test_lengthening_the_retention_setting_lengthens_every_entry(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    kept_id, _ = await _insert_event(test_db_env, age_days=800, retention_days=730)
    await _owner_execute(test_db_env, "UPDATE audit_retention_setting SET retention_days = 1000")

    result = await purge_expired_entries(worker_engine)

    assert result.deleted_count == 0
    assert kept_id in {row["id"] for row in await _remaining(test_db_env)}


async def test_the_purge_never_deletes_the_started_entry(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    await _insert_event(test_db_env, age_days=800, action="audit.started")
    await _insert_event(test_db_env, age_days=800)

    result = await purge_expired_entries(worker_engine)

    assert result.deleted_count == 1
    assert [row["action"] for row in await _remaining(test_db_env) if row["action"] == "audit.started"] == [
        "audit.started"
    ]
    # Y no se escribe una segunda: el principio del diario sigue siendo el primero.
    assert len([row for row in await _remaining(test_db_env) if row["action"] == "audit.started"]) == 1


# -- El rol: lo que la funcion SECURITY DEFINER permite y lo que no -----------


async def test_the_worker_cannot_read_audit_events_yet_the_purge_works_as_the_worker(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    await _insert_event(test_db_env, age_days=800)

    async with worker_engine.connect() as connection:
        with pytest.raises(DBAPIError) as excinfo:
            await connection.execute(text("SELECT id FROM audit_event"))
        assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
        await connection.rollback()
        assert await connection.scalar(text("SELECT current_user")) == test_db_env.db_worker.user

    assert (await purge_expired_entries(worker_engine)).deleted_count == 1


async def test_the_application_role_cannot_run_the_purge(test_db_env: Settings) -> None:
    await _insert_event(test_db_env, age_days=800)
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            with pytest.raises(DBAPIError) as excinfo:
                await connection.execute(text("SELECT * FROM audit_purge_expired_batch(10)"))
    finally:
        await engine.dispose()

    assert excinfo.value.orig.sqlstate == _INSUFFICIENT_PRIVILEGE
    assert len(await _remaining(test_db_env)) == 1


async def test_the_purge_function_leaves_a_row_that_has_not_expired(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    """Un lote no borra una fila viva. **Esto no prueba el disparador.**

    Se llamaba `..._does_not_bypass_the_delete_trigger` y afirmaba en su
    docstring que el disparador "sigue siendo la autoridad". No lo comprobaba:
    la fila tiene un dia, asi que el propio `WHERE` de
    `audit_purge_expired_batch` ya la excluye y el disparador no llega a
    ejecutarse nunca. La prueba pasaba igual con `audit_event_guard_delete`
    borrado -- exactamente la clase de ceguera que este proyecto lleva nueve
    casos arrastrando.

    Se queda con el nombre que describe lo que si comprueba. Al disparador lo
    atacan de verdad `test_audit_schema.py` (seccion DELETE) y
    `scripts/attack_audit_triggers.py`, con los roles reales.
    """
    fresh_id, _ = await _insert_event(test_db_env, age_days=1)

    async with worker_engine.connect() as connection:
        async with connection.begin():
            row = (
                await connection.execute(text("SELECT * FROM audit_purge_expired_batch(100)"))
            ).one()

    assert row.deleted_count == 0
    assert fresh_id in {r["id"] for r in await _remaining(test_db_env)}


async def test_a_batch_size_that_is_not_positive_is_rejected(
    test_db_env: Settings, worker_engine: AsyncEngine
) -> None:
    async with worker_engine.connect() as connection:
        with pytest.raises(DBAPIError):
            await connection.execute(text("SELECT * FROM audit_purge_expired_batch(0)"))
