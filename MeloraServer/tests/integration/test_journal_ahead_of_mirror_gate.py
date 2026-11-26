"""El estado que deja `melora journal import-from-backup`: el diario llega mas lejos que el espejo (M25 P9).

La importacion escribe el fichero del diario desde la exportacion de una copia; la base (el espejo) puede ir por
detras. Aqui se monta A MANO ese estado (fichero 1..H+2, contador H, sin marcador `restore-pending`, ficha `idle`) y
se mide lo que hace el arranque: S2 cierra la compuerta, la reconciliacion corre, su paso 8 repone las filas que
faltan y la compuerta se abre. Es el comportamiento CORRECTO y esta prueba lo fija para que un cambio de la compuerta
no deje al operador con la exportacion gastada y el servidor sin arrancar.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from melora.backup.reconciliation_run import run_reconciliation
from melora.backup.restore_gate import RestoreGateStatus, RestoreSignal, evaluate_restore_gate
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.platform.security_journal.writer import journal_path
from tests.integration.test_reconciliation_run import (  # noqa: F401  (fixture: pytest la resuelve por nombre)
    _KEYRING,
    _write_journal,
    engines,
)
from tests.support.mirror_journal import read_mirror_rows

pytestmark = pytest.mark.asyncio

LINES_BEYOND_MIRROR = 2


async def test_journal_ahead_of_mirror_trips_s2_alone_then_reconciliation_opens_the_gate(
    engines, tmp_path: Path
) -> None:
    owner, app = engines
    async with owner.connect() as conn:
        state = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        mirror_rows = await read_mirror_rows(conn, state.journal_generation)
    mirror_generation = int(state.journal_generation)
    journal_total = mirror_generation + LINES_BEYOND_MIRROR
    assert mirror_generation >= 1, "el diario de la base de pruebas no esta inicializado"
    _write_journal(journal_path(tmp_path), state.instance_id, mirror_rows, journal_total)
    journal_bytes_before = journal_path(tmp_path).read_bytes()
    assert not (tmp_path / RESTORE_MARKER_NAME).exists()

    async with app.connect() as conn:
        before = await evaluate_restore_gate(conn, instance_directory=tmp_path, keyring=_KEYRING)
        await conn.rollback()
    # S2 sola: sin marcador y con la ficha en `idle`, es la unica senal que explica el cierre.
    assert before.status is RestoreGateStatus.RECONCILIATION_PENDING
    assert before.signals == (RestoreSignal.S2_DATABASE_BEHIND_JOURNAL,)

    outcome = await run_reconciliation(
        owner, _KEYRING, instance_directory=tmp_path, claimant="journal-ahead", heartbeat_period_seconds=0.05
    )
    assert outcome.completed

    async with owner.connect() as conn:
        counter = (await conn.execute(text("SELECT journal_generation FROM security_journal_state"))).scalar_one()
        replayed = (
            await conn.execute(
                text("SELECT generation, journaled_at IS NOT NULL AS journaled FROM security_journal_entry "
                     "WHERE generation > :g ORDER BY generation"),
                {"g": mirror_generation},
            )
        ).all()
        reconciliation_state = (
            await conn.execute(text("SELECT state FROM restore_reconciliation WHERE id = 1"))
        ).scalar_one()
    assert counter == journal_total
    assert [(row.generation, row.journaled) for row in replayed] == [
        (generation, True) for generation in range(mirror_generation + 1, journal_total + 1)
    ]
    assert reconciliation_state == "idle"
    # La reconciliacion no reescribe el diario importado: la exportacion de un solo uso queda intacta.
    assert journal_path(tmp_path).read_bytes().startswith(journal_bytes_before)

    async with app.connect() as conn:
        after = await evaluate_restore_gate(conn, instance_directory=tmp_path, keyring=_KEYRING)
        await conn.rollback()
    assert after.is_open, after
