"""El enganche del actualizador de yt-dlp contra PostgreSQL real (ADR-0010 §4.2).

El lock de clase 6 es de **sesión**: solo una base real demuestra que lo que un
engine sostiene lo ve otro como ocupado, y que se suelta al salir, también
cuando el cuerpo lanza. La auditoría se escribe con el rol **worker**, que
puede insertar en `audit_event` pero no leerla.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    ChangeSummary,
    ToolchainUpdateResult,
    YtdlpVersion,
)
from melora.data.advisory_lock import try_hold_ytdlp_updater_lock
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.worker.ytdlp_update import record_audit_in_own_transaction


# Pool por defecto, no NullPool: con NullPool cerrar la conexión libera el lock de
# sesión aunque el código no lo suelte, y la prueba no detectaría la fuga que
# importa (conexión devuelta al pool con el lock puesto).
@pytest.fixture
async def worker_engines(test_db_env: Settings):
    await apply_migrations()
    first = create_async_engine(test_db_env.worker_database_url)
    second = create_async_engine(test_db_env.worker_database_url)
    try:
        yield first, second
    finally:
        await first.dispose()
        await second.dispose()


async def test_un_segundo_intento_no_obtiene_el_lock_hasta_que_el_primero_sale(worker_engines) -> None:
    first, second = worker_engines

    async with try_hold_ytdlp_updater_lock(first) as first_acquired:
        assert first_acquired is True
        async with try_hold_ytdlp_updater_lock(second) as second_acquired:
            assert second_acquired is False

    async with try_hold_ytdlp_updater_lock(second) as after_release:
        assert after_release is True


async def test_si_el_cuerpo_lanza_el_lock_queda_libre(worker_engines) -> None:
    first, second = worker_engines

    with pytest.raises(RuntimeError, match="boom"):
        async with try_hold_ytdlp_updater_lock(first) as acquired:
            assert acquired is True
            raise RuntimeError("boom")

    async with try_hold_ytdlp_updater_lock(second) as after_failure:
        assert after_failure is True


async def test_la_auditoria_la_escribe_el_rol_worker_como_system(
    test_db_env: Settings, worker_engines
) -> None:
    worker_engine, _ = worker_engines
    owner_engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with owner_engine.begin() as connection:
            await connection.execute(text("TRUNCATE audit_event"))

        entry = AuditEntry(
            action=AuditAction.TOOLCHAIN_YTDLP_UPDATE,
            outcome=AuditOutcome.SUCCEEDED,
            actor=AuditActor.system(),
            change_summary=ChangeSummary.toolchain_update(
                YtdlpVersion("2026.10.1"), YtdlpVersion("2026.10.14"), ToolchainUpdateResult.SWITCHED
            ),
        )
        await record_audit_in_own_transaction(worker_engine, entry)

        async with owner_engine.connect() as connection:
            rows = (
                await connection.execute(
                    text(
                        "SELECT actor_kind, action, outcome, change_summary FROM audit_event "
                        "WHERE action = 'toolchain.ytdlp.update'"
                    )
                )
            ).mappings().all()
            await connection.rollback()
    finally:
        await owner_engine.dispose()

    assert len(rows) == 1
    row = rows[0]
    assert row["actor_kind"] == "system"
    assert row["action"] == "toolchain.ytdlp.update"
    assert row["outcome"] == "succeeded"
    assert row["change_summary"] == {
        "from_version": "2026.10.1",
        "to_version": "2026.10.14",
        "result": "switched",
    }
