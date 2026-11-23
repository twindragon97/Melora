"""Paso 8 de la reconciliacion: reproduccion del espejo generacion a generacion y cierre (M25 P4-9, ADR-0044 §6.3).

El contador del diario no puede bajar nunca (0057), asi que estas pruebas parten del que haya en `melora_ci` y
construyen un fichero cuya ultima generacion es `H_db + 3`. Las filas del espejo que dejan se borran al final (el
propietario puede; los disparadores de la 0075 no vigilan el `DELETE`), pero el contador se queda donde esta.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.reconciliation_close import ReconciliationCounts, close_reconciliation
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.reconcile import (
    JournalReconciliationError,
    read_journal_fields,
    replay_journal_into_mirror,
)

pytestmark = pytest.mark.asyncio

_NEW_GENERATIONS = 3
_COUNTER = text("SELECT journal_generation FROM security_journal_state")
_ENTRIES_ABOVE = text(
    "SELECT generation, journaled_at FROM security_journal_entry WHERE generation > :g ORDER BY generation"
)


@pytest.fixture
async def engines(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    # Con el rol con que la reconciliacion corre en produccion (ADR-0004 §8.4); el nombre es historico.
    app = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with owner.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
    baseline = await _counter(owner)
    await _cleanup(owner, baseline)
    try:
        yield owner, app, baseline
    finally:
        await _cleanup(owner, baseline)
        await owner.dispose()
        await app.dispose()


async def _counter(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return (await conn.execute(_COUNTER)).scalar_one()


async def _cleanup(owner: AsyncEngine, baseline: int) -> None:
    async with owner.begin() as conn:
        await conn.execute(text("DELETE FROM security_journal_entry WHERE generation > :g"), {"g": baseline})
        await conn.execute(
            text("UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, lease_expires_at = NULL WHERE id = 1")
        )
        await conn.execute(text("TRUNCATE audit_event"))


async def _claim(owner: AsyncEngine) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'test', "
                "lease_expires_at = now() + interval '1 hour' WHERE id = 1"
            )
        )


def _write_journal(path: Path, total: int) -> None:
    """Una cadena valida de `total` generaciones: arranque sin sujeto y despues `user_disabled`."""
    instance_id = uuid.uuid4()
    previous = GENESIS_PREV
    lines: list[str] = []
    for generation in range(1, total + 1):
        subjectless = generation == 1
        line, previous = build_line(
            kind="journal_initialized" if subjectless else "user_disabled",
            instance_id=instance_id,
            generation=generation,
            at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=generation),
            subject_digest=None if subjectless else bytes([generation % 256]) * 32,
            digest_key_version=None if subjectless else 1,
            payload={},
            prev=previous,
        )
        lines.append(line)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def test_the_loop_reproduces_each_generation_with_the_triggers_on(engines, tmp_path: Path) -> None:
    owner, app, baseline = engines
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, baseline + _NEW_GENERATIONS)

    result = await replay_journal_into_mirror(app, read_journal_fields(journal))

    assert (result.replayed, result.final_generation) == (_NEW_GENERATIONS, baseline + _NEW_GENERATIONS)
    assert await _counter(owner) == baseline + _NEW_GENERATIONS
    async with owner.connect() as conn:
        rows = (await conn.execute(_ENTRIES_ABOVE, {"g": baseline})).all()
    assert [row.generation for row in rows] == [baseline + step for step in range(1, _NEW_GENERATIONS + 1)]
    pending = [row.generation for row in rows if row.journaled_at is None]
    assert pending == [], f"generaciones pendientes de volcar: {pending}"


async def test_a_mirror_row_above_the_counter_stops_the_loop_before_touching_it(engines, tmp_path: Path) -> None:
    owner, app, baseline = engines
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, baseline + _NEW_GENERATIONS)
    async with owner.begin() as conn:
        # R-2 impide plantar la fila con los disparadores puestos: se apagan solo para sembrar el defecto.
        await conn.execute(text("ALTER TABLE security_journal_entry DISABLE TRIGGER trg_security_journal_entry_insert_guard"))
        await conn.execute(
            text(
                "INSERT INTO security_journal_entry (generation, kind, payload, at) "
                "VALUES (:g, 'journal_initialized', '{}'::jsonb, now())"
            ),
            {"g": baseline + 5},
        )
        await conn.execute(text("ALTER TABLE security_journal_entry ENABLE TRIGGER trg_security_journal_entry_insert_guard"))

    with pytest.raises(JournalReconciliationError, match="por encima"):
        await replay_journal_into_mirror(app, read_journal_fields(journal))

    assert await _counter(owner) == baseline


async def test_close_deletes_the_marker_audits_once_and_goes_idle(engines, tmp_path: Path) -> None:
    owner, app, _ = engines
    (tmp_path / RESTORE_MARKER_NAME).write_text("{}", encoding="utf-8")
    await _claim(owner)

    await close_reconciliation(
        app, claimant="test", instance_directory=tmp_path, counts=ReconciliationCounts(3, 2, 1, 4, 5, 6, 7, 8, 9, 10)
    )

    assert not (tmp_path / RESTORE_MARKER_NAME).exists()
    async with owner.connect() as conn:
        audit = (
            await conn.execute(
                text(
                    "SELECT actor_kind, actor_user_id, actor_session_id, target_user_id, resource_type, resource_id, "
                    "change_summary FROM audit_event WHERE action = 'restore.reconciled'"
                )
            )
        ).all()
        state = (
            await conn.execute(
                text("SELECT state, last_reconciled_at, claimed_by, lease_expires_at FROM restore_reconciliation WHERE id = 1")
            )
        ).one()
    assert len(audit) == 1
    entry = audit[0]
    assert entry.actor_kind == "system"
    assert (entry.actor_user_id, entry.actor_session_id, entry.target_user_id, entry.resource_type, entry.resource_id) == (
        None, None, None, None, None,
    )
    # Solo recuentos: ningun identificador, digest ni nombre de permiso (TODOS los valores son enteros).
    # La comparacion es exacta a proposito: una clave nueva en el resumen de auditoria rompe aqui, para que
    # nada se cuele en la auditoria sin decidirlo. Al anadir una, se anade tambien aqui.
    assert entry.change_summary == {
        "generations_replayed": 3,
        "tombstones_restored": 2,
        "users_disabled_count": 1,
        "statuses_reapplied_count": 4,
        "roles_reapplied_count": 5,
        "permission_diffs_reapplied_count": 6,
        "reapply_skipped_count": 7,
        "reapply_protected_owner_skipped_count": 8,
        "external_accounts_unlinked_count": 9,
        "credentials_marked_must_change_count": 10,
    }
    assert state.state == "idle"
    assert state.last_reconciled_at is not None
    assert (state.claimed_by, state.lease_expires_at) == (None, None)


async def test_a_failed_idle_marking_leaves_no_committed_audit_and_keeps_the_marker(
    engines, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.backup import reconciliation_close

    owner, app, _ = engines
    (tmp_path / RESTORE_MARKER_NAME).write_text("{}", encoding="utf-8")
    await _claim(owner)

    async def failing_mark(connection, *, claimant):
        raise RuntimeError("marcado fallido")

    monkeypatch.setattr(reconciliation_close, "mark_reconciled", failing_mark)
    with pytest.raises(RuntimeError, match="marcado fallido"):
        await close_reconciliation(
            app, claimant="test", instance_directory=tmp_path, counts=ReconciliationCounts(0, 0, 0, 0, 0, 0, 0, 0)
        )

    assert (tmp_path / RESTORE_MARKER_NAME).exists()
    async with owner.connect() as conn:
        count = (await conn.execute(text("SELECT count(*) FROM audit_event WHERE action = 'restore.reconciled'"))).scalar_one()
        state = (await conn.execute(text("SELECT state FROM restore_reconciliation WHERE id = 1"))).scalar_one()
    assert count == 0
    assert state == "running"


async def test_close_without_a_marker_does_not_fail(engines, tmp_path: Path) -> None:
    owner, app, _ = engines
    await _claim(owner)

    await close_reconciliation(
        app, claimant="test", instance_directory=tmp_path, counts=ReconciliationCounts(0, 0, 0, 0, 0, 0, 0, 0)
    )

    async with owner.connect() as conn:
        assert (await conn.execute(text("SELECT state FROM restore_reconciliation WHERE id = 1"))).scalar_one() == "idle"
