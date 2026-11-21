"""El orquestador de la reconciliacion de punta a punta contra `melora_ci` (M25 P4).

Un diario de pega con la cadena valida de la instancia y tantas generaciones como el contador: la reconciliacion
completa tiene que dejar la compuerta ABIERTA al reevaluarla, que es lo unico que el arranque de `api` mira.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.reconciliation_run import run_reconciliation
from melora.backup.restore_gate import RestoreGateStatus, evaluate_restore_gate
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.writer import journal_path

pytestmark = pytest.mark.asyncio

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})


@pytest.fixture
async def engines(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    async with owner.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == "melora_ci"
    await _reset(owner)
    seeded_owner = await _seed_owner_if_none(owner)
    try:
        yield owner, app
    finally:
        if seeded_owner is not None:
            async with owner.begin() as conn:
                await conn.execute(text("DELETE FROM app_user WHERE id = :id"), {"id": seeded_owner})
        await _reset(owner)
        await owner.dispose()
        await app.dispose()


async def _seed_owner_if_none(owner: AsyncEngine) -> uuid.UUID | None:
    """Una base restaurada siempre tiene Owner; el paso 4b falla cerrado si tras reaplicar no queda ninguno."""
    async with owner.begin() as conn:
        if (await conn.execute(text("SELECT count(*) FROM app_user WHERE role = 'owner'"))).scalar_one():
            return None
        user_id = uuid.uuid4()
        await conn.execute(
            text(
                "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                "created_at, updated_at, subject_digest, digest_key_version) "
                "VALUES (:id, :name, :email, :name, '$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                "'owner', 'active', now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)"
            ),
            {"id": user_id, "name": f"rr-owner-{user_id.hex[:8]}", "email": f"rr-owner-{user_id.hex[:8]}@example.test"},
        )
        return user_id


async def _reset(owner: AsyncEngine) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, lease_expires_at = NULL, "
                 "heartbeat_at = NULL, failed_step = NULL, error_code = NULL WHERE id = 1")
        )
        await conn.execute(text("TRUNCATE audit_event"))


def _write_journal(path: Path, instance_id: uuid.UUID, total: int) -> None:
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
    # `write_bytes`: `write_text` traduce el salto a CRLF en Windows y el diario exige `\n` exacto.
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


async def test_a_full_reconciliation_leaves_the_gate_open(engines, tmp_path: Path) -> None:
    owner, app = engines
    async with owner.connect() as conn:
        state = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
    assert state.journal_generation >= 1, "el diario de melora_ci no esta inicializado"
    _write_journal(journal_path(tmp_path), state.instance_id, state.journal_generation)
    (tmp_path / RESTORE_MARKER_NAME).write_text("{}", encoding="utf-8")
    async with owner.begin() as conn:
        await conn.execute(text("UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1"))

    async with app.connect() as conn:
        before = await evaluate_restore_gate(conn, instance_directory=tmp_path, keyring=_KEYRING)
    assert before.status is RestoreGateStatus.RECONCILIATION_PENDING, "la prueba no parte de una compuerta cerrada"

    outcome = await run_reconciliation(
        owner, _KEYRING, instance_directory=tmp_path,
        claimant="integration-test", heartbeat_period_seconds=0.05,
    )

    assert outcome.completed
    async with owner.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT state, last_reconciled_at, claimed_by, lease_expires_at, failed_step "
                     "FROM restore_reconciliation WHERE id = 1")
            )
        ).one()
        audited = (await conn.execute(text("SELECT count(*) FROM audit_event WHERE action = 'restore.reconciled'"))).scalar_one()
    assert row.state == "idle"
    assert row.last_reconciled_at is not None
    assert (row.claimed_by, row.lease_expires_at, row.failed_step) == (None, None, None)
    assert audited == 1
    assert not (tmp_path / RESTORE_MARKER_NAME).exists()
    async with app.connect() as conn:
        after = await evaluate_restore_gate(conn, instance_directory=tmp_path, keyring=_KEYRING)
        await conn.rollback()
    assert after.is_open, after
