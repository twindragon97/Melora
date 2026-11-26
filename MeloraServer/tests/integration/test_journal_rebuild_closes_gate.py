"""`journal rebuild-from-db --database-was-restored` no deja vivos los accesos (M25 P9).

Con la declaracion de que la base se restauro, la orden reconstruye el diario desde el espejo y las cuentas borradas
despues del volcado resucitan por diseno. Lo que no puede pasar es que ademas conserven sus sesiones: la reconciliacion
que las revoca solo corre si la compuerta esta CERRADA, y tras reconstruir ninguna senal la cierra por si sola. Aqui se
mide con el evaluador REAL de la compuerta, sobre la base de pruebas, y que la reconciliacion real sabe salir de ese
estado (si no, la compuerta cerrada seria un callejon).

El espejo de `melora_ci`/`melora_b_ci` es compartido y no empieza en la generacion 1, asi que la reconstruccion no puede
leerlo tal cual: se sustituye SOLO la lectura del espejo por una sintetica; el estado de restauracion y la compuerta son
los reales.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from melora.backup.reconciliation_run import run_reconciliation
from melora.backup.restore_gate import RestoreGateStatus, RestoreSignal, evaluate_restore_gate
from melora.platform.security_journal import rebuild as rebuild_module
from melora.platform.security_journal.rebuild import rebuild_journal_from_mirror
from melora.platform.security_journal.startup import MirrorState
from melora.platform.security_journal.writer import JournalWrittenButNotClosed, _ExclusiveFileLock, journal_path
from tests.integration.test_reconciliation_run import (  # noqa: F401  (fixture: pytest la resuelve por nombre)
    _KEYRING,
    _write_journal,
    engines,
)
from tests.support.mirror_journal import read_mirror_rows

pytestmark = pytest.mark.asyncio

_SYNTHETIC_LINES = 3


@pytest.fixture
def synthetic_mirror(monkeypatch: pytest.MonkeyPatch) -> None:
    instance_id = str(uuid.uuid4())
    rows = [
        SimpleNamespace(
            generation=generation,
            kind="journal_initialized" if generation == 1 else "user_disabled",
            subject_digest=None if generation == 1 else bytes([generation]) * 32,
            digest_key_version=None if generation == 1 else 1,
            payload={},
            at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=generation),
        )
        for generation in range(1, _SYNTHETIC_LINES + 1)
    ]
    state = MirrorState(instance_id=instance_id, generation=_SYNTHETIC_LINES, max_journaled_generation=_SYNTHETIC_LINES)

    async def read_synthetic_mirror(engine, journal_file):
        rebuild_module.require_journal_is_lost(journal_file)
        return state, rows

    monkeypatch.setattr(rebuild_module, "_read_mirror", read_synthetic_mirror)


async def _rebuild(owner, directory: Path, *, database_was_restored: bool) -> None:
    await rebuild_journal_from_mirror(
        owner,
        journal_path(directory),
        _KEYRING,
        directory / "checkpoint",
        database_was_restored=database_was_restored,
    )


async def _gate(app, directory: Path):
    async with app.connect() as conn:
        gate = await evaluate_restore_gate(conn, instance_directory=directory, keyring=_KEYRING)
        await conn.rollback()
    return gate


async def _reconciliation_state(owner) -> str:
    async with owner.connect() as conn:
        return (await conn.execute(text("SELECT state FROM restore_reconciliation WHERE id = 1"))).scalar_one()


async def test_rebuild_declared_restored_leaves_the_gate_closed(engines, synthetic_mirror, tmp_path: Path) -> None:
    owner, app = engines
    await _rebuild(owner, tmp_path, database_was_restored=True)

    gate = await _gate(app, tmp_path)
    assert gate.status is RestoreGateStatus.RECONCILIATION_PENDING, gate
    assert RestoreSignal.S3_RECONCILIATION_UNFINISHED in gate.signals
    assert await _reconciliation_state(owner) == "pending"


async def test_rebuild_written_but_not_closed_still_leaves_the_gate_closed(
    engines, synthetic_mirror, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El camino que antes dejaba el diario escrito y el estado en `idle`: error DESPUES del `fsync`."""
    owner, app = engines
    original_release = _ExclusiveFileLock.release

    def release_then_fail(self: _ExclusiveFileLock) -> None:
        original_release(self)
        raise OSError("fallo al soltar el cerrojo")

    monkeypatch.setattr(_ExclusiveFileLock, "release", release_then_fail)
    with pytest.raises(JournalWrittenButNotClosed):
        await _rebuild(owner, tmp_path, database_was_restored=True)
    monkeypatch.setattr(_ExclusiveFileLock, "release", original_release)

    assert journal_path(tmp_path).stat().st_size > 0
    gate = await _gate(app, tmp_path)
    assert gate.status is RestoreGateStatus.RECONCILIATION_PENDING, gate
    assert await _reconciliation_state(owner) == "pending"


async def test_rebuild_whose_write_failed_after_pending_is_repeatable_with_the_flag(
    engines, synthetic_mirror, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dejar `pending` antes del diario no estorba repetir: la bandera no lee el estado y el `UPDATE` es no-op."""
    owner, app = engines
    real_write = rebuild_module.write_new_journal

    def failing_write(*_args, **_kwargs):
        raise OSError("disco lleno")

    monkeypatch.setattr(rebuild_module, "write_new_journal", failing_write)
    with pytest.raises(OSError, match="disco lleno"):
        await _rebuild(owner, tmp_path, database_was_restored=True)
    assert await _reconciliation_state(owner) == "pending"
    assert not journal_path(tmp_path).exists()

    monkeypatch.setattr(rebuild_module, "write_new_journal", real_write)
    await _rebuild(owner, tmp_path, database_was_restored=True)

    assert journal_path(tmp_path).stat().st_size > 0
    assert await _reconciliation_state(owner) == "pending"
    gate = await _gate(app, tmp_path)
    assert gate.status is RestoreGateStatus.RECONCILIATION_PENDING, gate


async def test_rebuild_without_the_declaration_leaves_no_state_behind(engines, synthetic_mirror, tmp_path: Path) -> None:
    owner, _ = engines
    await _rebuild(owner, tmp_path, database_was_restored=False)

    assert await _reconciliation_state(owner) == "idle"


async def test_rebuild_declared_restored_does_not_overwrite_an_unfinished_reconciliation(
    engines, synthetic_mirror, tmp_path: Path
) -> None:
    owner, _ = engines
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE restore_reconciliation SET state = 'failed', failed_step = 4, error_code = 'step_failed' "
                "WHERE id = 1"
            )
        )
    await _rebuild(owner, tmp_path, database_was_restored=True)

    assert await _reconciliation_state(owner) == "failed"


async def test_reconciliation_started_from_pending_completes_and_opens_the_gate(engines, tmp_path: Path) -> None:
    """La compuerta cerrada por `pending` no es un callejon: la reconciliacion real arranca de ahi y la abre."""
    owner, app = engines
    async with owner.connect() as conn:
        mirror_state = (
            await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))
        ).one()
        mirror_rows = await read_mirror_rows(conn, mirror_state.journal_generation)
    _write_journal(journal_path(tmp_path), mirror_state.instance_id, mirror_rows, int(mirror_state.journal_generation))
    async with owner.begin() as conn:
        await conn.execute(text("UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1"))
    assert not (await _gate(app, tmp_path)).is_open

    outcome = await run_reconciliation(
        owner, _KEYRING, instance_directory=tmp_path, claimant="from-pending", heartbeat_period_seconds=0.05
    )

    assert outcome.completed
    assert await _reconciliation_state(owner) == "idle"
    assert (await _gate(app, tmp_path)).is_open
