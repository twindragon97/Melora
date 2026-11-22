"""0080 `restore_purge_expired_audit` y el paso 6 (M25 P4-8b): la retencion de la auditoria, como `melora_app`.

La fixture vacia `audit_event` (su DELETE esta bloqueado por la retencion) y deja `restore_reconciliation` en `idle`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.reconciliation_audit_retention import apply_audit_retention
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

_INSERT_EVENT = text(
    "INSERT INTO audit_event (id, occurred_at, action, outcome, actor_kind, change_summary, retention_days_at_insert) "
    "VALUES (:id, :occurred_at, 'auth.session.revoked', 'succeeded', 'system', '{}'::jsonb, 730)"
)
_CLAIM = text(
    "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'test', "
    "lease_expires_at = now() + interval '1 hour' WHERE id = 1"
)


async def _reset(owner: AsyncEngine) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, lease_expires_at = NULL WHERE id = 1")
        )
        await conn.execute(text("TRUNCATE audit_event"))


@pytest.fixture
async def engines(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    # Con el rol con que la reconciliacion corre en produccion (ADR-0004 §8.4); el nombre es historico.
    app = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with owner.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
    await _reset(owner)
    try:
        yield owner, app
    finally:
        await _reset(owner)
        await owner.dispose()
        await app.dispose()


async def _seed(owner: AsyncEngine, age_days: int) -> uuid.UUID:
    event_id = uuid.uuid4()
    async with owner.begin() as conn:
        await conn.execute(
            _INSERT_EVENT, {"id": event_id, "occurred_at": datetime.now(timezone.utc) - timedelta(days=age_days)}
        )
    return event_id


async def _ids(owner: AsyncEngine) -> set[uuid.UUID]:
    async with owner.connect() as conn:
        return {row[0] for row in await conn.execute(text("SELECT id FROM audit_event WHERE action <> 'audit.retention.purged'"))}


async def _claim(owner: AsyncEngine) -> None:
    async with owner.begin() as conn:
        await conn.execute(_CLAIM)


async def test_purga_la_caducada_y_conserva_la_vigente(engines) -> None:
    owner, app = engines
    expired = await _seed(owner, 800)
    fresh = await _seed(owner, 1)
    await _claim(owner)

    result = await apply_audit_retention(app)

    assert result.deleted_count == 1
    remaining = await _ids(owner)
    assert fresh in remaining
    assert expired not in remaining
    async with owner.connect() as conn:
        summary = (
            await conn.execute(text("SELECT count(*) FROM audit_event WHERE action = 'audit.retention.purged' AND actor_kind = 'system'"))
        ).scalar_one()
    assert summary == 1


async def test_con_la_fila_en_idle_la_funcion_falla(engines) -> None:
    owner, app = engines
    expired = await _seed(owner, 800)

    with pytest.raises(DBAPIError, match="no hay una reconciliacion reclamada") as raised:
        await apply_audit_retention(app)
    assert raised.value.orig.sqlstate == "ME020"
    assert expired in await _ids(owner)


async def test_privilegios_de_melora_app(engines) -> None:
    owner, _ = engines
    async with owner.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT has_table_privilege('melora_app', 'audit_event', 'INSERT') AS can_insert, "
                    "has_function_privilege('melora_app', 'public.audit_purge_expired_batch(integer)', 'EXECUTE') AS batch, "
                    "has_function_privilege('melora_app', 'public.restore_purge_expired_audit(integer)', 'EXECUTE') AS restore, "
                    "has_function_privilege('melora_worker', 'public.restore_purge_expired_audit(integer)', 'EXECUTE') AS worker_restore, "
                    "has_function_privilege('melora_backup', 'public.restore_purge_expired_audit(integer)', 'EXECUTE') AS backup_restore"
                )
            )
        ).one()
    assert row.can_insert is True
    assert row.batch is False
    # 0082: la purga de la reconciliacion ya no es de `melora_app` (corre como propietario).
    assert row.restore is False
    assert (row.worker_restore, row.backup_restore) == (False, False)


async def test_melora_app_no_puede_ejecutar_la_purga_directa_ni_con_la_reconciliacion_running(
    engines, test_db_env: Settings
) -> None:
    # A proposito con `melora_app` de verdad: el fixture `engines` usa el rol de la reconciliacion.
    # Desde 0082 tampoco puede ejecutar `restore_purge_expired_audit`, ni siquiera con la fila en running.
    owner, _ = engines
    await _claim(owner)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        for call in (
            "SELECT * FROM public.audit_purge_expired_batch(10)",
            "SELECT * FROM public.restore_purge_expired_audit(10)",
        ):
            async with app.connect() as conn:
                with pytest.raises(DBAPIError) as raised:
                    await conn.execute(text(call))
                assert raised.value.orig.sqlstate == "42501", call
    finally:
        await app.dispose()
