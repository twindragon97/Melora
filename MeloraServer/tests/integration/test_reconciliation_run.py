"""El orquestador de la reconciliacion de punta a punta contra `melora_ci` (M25 P4).

Un diario de pega con la cadena valida de la instancia y tantas generaciones como el contador: la reconciliacion
completa tiene que dejar la compuerta ABIERTA al reevaluarla, que es lo unico que el arranque de `api` mira.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.reconciliation_claim import claim_reconciliation
from melora.backup.reconciliation_run import run_reconciliation
from melora.backup.restore_gate import RestoreGateStatus, evaluate_restore_gate
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal.writer import journal_path
from tests.support.mirror_journal import build_chain_lines, read_mirror_rows, seed_pending_row

pytestmark = pytest.mark.asyncio

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})


@pytest.fixture
async def engines(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    async with owner.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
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


def _write_journal(path: Path, instance_id: uuid.UUID, mirror_rows: Mapping[int, Any], total: int) -> None:
    """Autentico hasta el contador (L3): las pendientes que otras pruebas dejen tienen que coincidir con su linea."""
    lines = build_chain_lines(instance_id, mirror_rows, total)
    # `write_bytes`: `write_text` traduce el salto a CRLF en Windows y el diario exige `\n` exacto.
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


async def _closed_by_restore(owner: AsyncEngine, instance_directory: Path, *, marker: bool, journal_ahead: bool) -> None:
    """Una base restaurada que llega en `idle`: la cierra el marcador (S1) o el diario por delante (S2)."""
    async with owner.connect() as conn:
        state = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        mirror_rows = await read_mirror_rows(conn, state.journal_generation)
    total = state.journal_generation + (1 if journal_ahead else 0)
    _write_journal(journal_path(instance_directory), state.instance_id, mirror_rows, total)
    if marker:
        (instance_directory / RESTORE_MARKER_NAME).write_text("{}", encoding="utf-8")


@pytest.mark.parametrize("marker,journal_ahead", [(True, False), (False, True)], ids=["marcador_S1", "desfase_S2"])
async def test_el_primer_reclamo_de_una_base_restaurada_en_idle_sigue_funcionando(
    engines, tmp_path: Path, marker: bool, journal_ahead: bool
) -> None:
    owner, _ = engines
    await _closed_by_restore(owner, tmp_path, marker=marker, journal_ahead=journal_ahead)
    claim = await claim_reconciliation(owner, claimant="primera", instance_directory=tmp_path, keyring=_KEYRING)
    assert (claim.claimed, claim.not_needed) == (True, False)


async def test_una_segunda_reconciliacion_sobre_una_instancia_ya_abierta_no_tira_las_sesiones(
    engines, tmp_path: Path
) -> None:
    """La carrera de M2: A reconcilia y cierra; B, que vio la compuerta cerrada antes, reclama despues.

    Se comprueba por el efecto: la sesion de un usuario sigue viva. El paso 4 revoca TODAS las de la instancia.
    """
    owner, _ = engines
    await _closed_by_restore(owner, tmp_path, marker=True, journal_ahead=False)
    first = await run_reconciliation(
        owner, _KEYRING, instance_directory=tmp_path, claimant="replica-a", heartbeat_period_seconds=0.05
    )
    assert first.completed
    session_id = uuid.uuid4()
    async with owner.begin() as conn:
        user_id = (await conn.execute(text("SELECT id FROM app_user LIMIT 1"))).scalar_one()
        await conn.execute(
            text(
                "INSERT INTO session (id, user_id, access_token_hash, access_token_expires_at, device_name, "
                "platform, device_id, remember_device, created_at, last_seen_at, expires_at, absolute_expires_at) "
                "VALUES (:id, :user_id, :hash, now() + interval '1 hour', 'dispositivo', 'test', :device_id, "
                "false, now(), now(), now() + interval '1 day', now() + interval '1 day')"
            ),
            {"id": session_id, "user_id": user_id, "hash": uuid.uuid4().bytes * 2, "device_id": str(uuid.uuid4())},
        )
    try:
        second = await run_reconciliation(
            owner, _KEYRING, instance_directory=tmp_path, claimant="replica-b", heartbeat_period_seconds=0.05
        )
        async with owner.connect() as conn:
            revoked_at = (
                await conn.execute(text("SELECT revoked_at FROM session WHERE id = :id"), {"id": session_id})
            ).scalar_one()
    finally:
        async with owner.begin() as conn:
            await conn.execute(text("DELETE FROM session WHERE id = :id"), {"id": session_id})
    assert (second.completed, second.held_by, second.not_needed) == (False, None, True)
    assert revoked_at is None, "la segunda reconciliacion revoco la sesion de una instancia que ya servia"


@pytest.mark.parametrize("with_pending_row", [False, True])
async def test_a_full_reconciliation_leaves_the_gate_open(engines, tmp_path: Path, with_pending_row: bool) -> None:
    owner, app = engines
    pending_generation = await seed_pending_row(owner) if with_pending_row else None
    async with owner.connect() as conn:
        state = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        mirror_rows = await read_mirror_rows(conn, state.journal_generation)
    assert state.journal_generation >= 1, "el diario de melora_ci no esta inicializado"
    _write_journal(journal_path(tmp_path), state.instance_id, mirror_rows, state.journal_generation)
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
    if pending_generation is not None:
        async with owner.connect() as conn:
            journaled_at = (await conn.execute(
                text("SELECT journaled_at FROM security_journal_entry WHERE generation = :g"),
                {"g": pending_generation})).scalar_one()
        assert journaled_at is not None, "el paso 2 no marco la pendiente que ya estaba en el fichero"
    assert not (tmp_path / RESTORE_MARKER_NAME).exists()
    async with app.connect() as conn:
        after = await evaluate_restore_gate(conn, instance_directory=tmp_path, keyring=_KEYRING)
        await conn.rollback()
    assert after.is_open, after
