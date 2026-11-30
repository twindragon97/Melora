"""Los caminos nuevos de M25 P9 medidos contra la base de pruebas, sin dobles de SQL.

Las pruebas unitarias de `restore_pending.py` y de `journal_import.py` usan un motor de pega que NO ejecuta el SQL, asi
que la clausula `WHERE id = 1 AND state = 'idle'` no esta probada alli. Aqui se ejecuta de verdad (P1), se recorre la
cadena completa de la orden de importar (P2: orden -> compuerta real -> reconciliacion real) y se mide que el arranque
real se niega ante un punto de control contradictorio y NO ante uno ausente (P3).

La base la fija `MELORA_TEST_DB_NAME`; ningun nombre de base va escrito aqui. El fixture `engines` (y con el, el reseteo
de `restore_reconciliation` y de `audit_event`) es el de `test_reconciliation_run.py`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from melora.backup.reconciliation_run import run_reconciliation
from melora.backup.restore_gate import RestoreGateStatus, evaluate_restore_gate
from melora.platform.config import Settings
from melora.platform.security_journal import journal_import as journal_import_module
from melora.platform.security_journal import startup
from melora.platform.security_journal.checkpoint import checkpoint_mac, write_checkpoint
from melora.platform.security_journal.format import parse_line, validate_chain
from melora.platform.security_journal.journal_import import import_journal_export
from melora.platform.security_journal.restore_pending import RestoreStateNotLeftPending, leave_restore_pending
from melora.platform.security_journal.startup import JournalStartupRefused
from melora.platform.security_journal.writer import journal_path
from tests.integration.test_reconciliation_run import (  # noqa: F401  (fixture: pytest la resuelve por nombre)
    _KEYRING,
    engines,
)
from tests.support.mirror_journal import build_chain_lines, read_mirror_rows, seed_pending_row

pytestmark = pytest.mark.asyncio

_KEY_VERSION = 1


async def _state_row(owner):
    async with owner.connect() as conn:
        return (
            await conn.execute(
                text("SELECT state, claimed_by, failed_step, error_code FROM restore_reconciliation WHERE id = 1")
            )
        ).one()


@pytest.fixture(autouse=True)
async def _mirror_without_leftovers(engines):
    """Vacia el espejo antes de cada prueba, porque en la base de pruebas compartida un espejo CONTIGUO es inalcanzable.

    Medido el 2026-11-30, y encontrado por la bateria completa (estas pruebas pasaban solas y fallaban dentro):
    47 pruebas de integracion hacen `TRUNCATE security_journal_entry` y ninguna baja el contador, asi que al llegar
    aqui el espejo tiene filas solo en la cola (medido: 127 y 128 con el contador en 128).
    `_cross_check_against_mirror` exige las filas anexadas contiguas `1..H_b`, y reponer las de abajo es imposible:
    el gatillo de 0075 rechaza insertar una generacion pasada (`ME_INSERT`) y rechaza bajar el contador (`ME_LOWER`).
    El unico estado limpio es el espejo VACIO con el contador donde este, que es lo que hacen esas 47.

    No es un defecto de produccion: en `src` no hay ningun `DELETE` ni `TRUNCATE` del espejo (lo dice tambien
    `startup.py`), asi que la no-contiguidad es un artefacto de la base compartida.

    Lo que el espejo vacio deja de medir, dicho entero para que nadie crea que estas pruebas cubren mas de lo que
    cubren (los dos puntos los encontro la revision del 2026-11-30, y el segundo lo confirme midiendo que la
    importacion NO marca `journaled_at`: solo lee las filas que ya lo tienen):

    - `H_b` es `None`, asi que el cuerpo byte a byte de `_cross_check_against_mirror` NO se recorre aqui. Lo cubren
      las pruebas unitarias.
    - La ventana del arranque (`_READ_JOURNALED_WINDOW_SQL`, con `journaled_at IS NOT NULL`) devuelve CERO filas, asi
      que el contraste ventana/espejo tampoco se recorre. La prueba del punto de control AUSENTE mide por tanto la
      politica del punto de control y nada mas; su hermana, la del contradictorio, se niega antes de ese contraste.

    Lo que estas si miden: la clausula SQL real de `leave_restore_pending`, la cadena entera de la orden de importar
    y la decision real del arranque ante el punto de control. La fila PENDIENTE que se siembra despues le da al paso 2
    de la reconciliacion una fila de verdad que marcar, para que esa pata no sea degenerada.
    """
    owner, _ = engines
    async with owner.begin() as conn:
        await conn.execute(text("TRUNCATE security_journal_entry"))
    await seed_pending_row(owner)


# --- P1: la clausula SQL de `leave_restore_pending` ---------------------------------------------------------------


async def test_leave_restore_pending_writes_pending_from_idle(engines) -> None:
    owner, _ = engines
    assert (await _state_row(owner)).state == "idle"

    await leave_restore_pending(owner)

    assert (await _state_row(owner)).state == "pending"


async def test_leave_restore_pending_does_not_overwrite_a_running_reconciliation_and_does_not_raise(engines) -> None:
    owner, _ = engines
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'live-claimant', "
                "lease_expires_at = now() + interval '1 hour' WHERE id = 1"
            )
        )

    await leave_restore_pending(owner)

    row = await _state_row(owner)
    assert (row.state, row.claimed_by) == ("running", "live-claimant")


async def test_leave_restore_pending_does_not_overwrite_a_failed_reconciliation_and_does_not_raise(engines) -> None:
    owner, _ = engines
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE restore_reconciliation SET state = 'failed', failed_step = 4, error_code = 'step_failed' "
                "WHERE id = 1"
            )
        )

    await leave_restore_pending(owner)

    row = await _state_row(owner)
    assert (row.state, row.failed_step, row.error_code) == ("failed", 4, "step_failed")


async def test_leave_restore_pending_raises_when_the_single_row_is_missing(engines) -> None:
    """El `UPDATE` afecta a 0 filas y no lanza: solo la relectura se entera. Es el caso que motivo la relectura."""
    owner, _ = engines
    async with owner.connect() as conn:
        last_reconciled_at = (
            await conn.execute(text("SELECT last_reconciled_at FROM restore_reconciliation WHERE id = 1"))
        ).scalar_one()
    async with owner.begin() as conn:
        await conn.execute(text("DELETE FROM restore_reconciliation WHERE id = 1"))
    try:
        with pytest.raises(RestoreStateNotLeftPending):
            await leave_restore_pending(owner)
    finally:
        async with owner.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO restore_reconciliation (id, state, last_reconciled_at) "
                    "VALUES (1, 'idle', :last_reconciled_at) ON CONFLICT (id) DO NOTHING"
                ),
                {"last_reconciled_at": last_reconciled_at},
            )
    assert (await _state_row(owner)).state == "idle"


# --- P2: importar cierra la compuerta, y la reconciliacion real la abre -------------------------------------------


async def _mirror(owner):
    async with owner.connect() as conn:
        state = (
            await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))
        ).one()
        rows = await read_mirror_rows(conn, state.journal_generation)
    return str(state.instance_id), int(state.journal_generation), rows


def _export_block(instance_id: str, lines: list[str]) -> dict:
    last_generation, last_sha256 = validate_chain(lines)
    return {
        "file": "journal.jsonl",
        "lines": len(lines),
        "last_generation": last_generation,
        "last_sha256": last_sha256,
        "key_version": _KEY_VERSION,
        "mac": checkpoint_mac(_KEYRING, last_generation, last_sha256, _KEY_VERSION, instance_id),
    }


def _write_export(directory: Path, lines: list[str]) -> Path:
    export_file = directory / "export.jsonl"
    # `write_bytes`: `write_text` traduce el salto a CRLF en Windows y el diario exige `\n` exacto.
    export_file.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return export_file


async def _gate(app, directory: Path):
    async with app.connect() as conn:
        gate = await evaluate_restore_gate(conn, instance_directory=directory, keyring=_KEYRING)
        await conn.rollback()
    return gate


async def test_import_whose_tail_is_exactly_the_mirror_still_closes_the_gate_and_reconciliation_opens_it(
    engines, tmp_path: Path
) -> None:
    """El caso que motivo la pieza: la exportacion llega EXACTAMENTE al contador del espejo, asi que S2 (que compara
    esos dos numeros) no dispara. Sin la marca de `pending` no queda ninguna senal, la compuerta abre y las sesiones
    de las cuentas resucitadas sobreviven.

    «La cola es la del espejo» hay que entenderlo del CONTADOR, no de las filas: las filas de abajo las vacia el
    fixture por el motivo que explica, y la unica que queda (la pendiente) es la que marca el paso 2."""
    owner, app = engines
    instance_id, generation, mirror_rows = await _mirror(owner)
    lines = build_chain_lines(instance_id, mirror_rows, generation)
    export_file = _write_export(tmp_path, lines)

    result = await import_journal_export(
        owner,
        export_file,
        _export_block(instance_id, lines),
        _KEYRING,
        journal_path(tmp_path),
        tmp_path / "checkpoint",
        accept_journal_loss=False,
        acknowledged_records_lost=None,
    )

    assert result.lines_imported == generation == len(lines)
    assert (await _state_row(owner)).state == "pending"
    gate = await _gate(app, tmp_path)
    assert gate.status is RestoreGateStatus.RECONCILIATION_PENDING, gate

    outcome = await run_reconciliation(
        owner, _KEYRING, instance_directory=tmp_path, claimant="after-import", heartbeat_period_seconds=0.05
    )

    assert outcome.completed
    assert (await _state_row(owner)).state == "idle"
    assert (await _gate(app, tmp_path)).is_open


async def test_a_rejected_import_leaves_the_gate_open(engines, tmp_path: Path) -> None:
    """Validar primero: un rechazo no puede dejar `pending` (la orden no ha escrito nada y es repetible)."""
    owner, app = engines
    instance_id, generation, mirror_rows = await _mirror(owner)
    lines = build_chain_lines(instance_id, mirror_rows, generation)
    export_file = _write_export(tmp_path, lines)
    forged_block = {**_export_block(instance_id, lines), "mac": "0" * 64}

    # `match`: sin el, esta prueba salio VERDE por el motivo equivocado (el espejo no contiguo la rechazaba igual),
    # que es como la bateria completa encontro el fixture que faltaba. El rechazo tiene que ser el del MAC forjado.
    with pytest.raises(journal_import_module.JournalImportError, match="El MAC de la exportacion no cuadra"):
        await import_journal_export(
            owner,
            export_file,
            forged_block,
            _KEYRING,
            journal_path(tmp_path),
            tmp_path / "checkpoint",
            accept_journal_loss=False,
            acknowledged_records_lost=None,
        )

    assert (await _state_row(owner)).state == "idle"
    assert not journal_path(tmp_path).exists()
    # El nombre promete la COMPUERTA, asi que hay que evaluarla: que el estado siga en `idle` es la causa, no el
    # efecto, y sin esta linea la prueba no media lo que dice (hallazgo de la revision del 2026-11-30).
    assert (await _gate(app, tmp_path)).is_open


# --- P3: punto de control contradictorio frente a ausente, con el arranque real -----------------------------------

_BEYOND_MIRROR = 3


async def _import_with_failed_reseed(owner, tmp_path: Path, monkeypatch, *, leave_contradicting: bool):
    """Importa aceptando la perdida, con un punto de control POR DELANTE, y hace que la resiembra no atestigue la cola.

    El punto de control viejo se aparta de verdad (esa parte es real); solo se sustituye `write_checkpoint` del modulo
    de importar: o no escribe (queda AUSENTE) o deja uno usable que contradice la cola (sha equivocado)."""
    instance_id, generation, mirror_rows = await _mirror(owner)
    full_chain = build_chain_lines(instance_id, mirror_rows, generation + _BEYOND_MIRROR + 2)
    exported = full_chain[: generation + _BEYOND_MIRROR]
    shas = {int(parse_line(line)["generation"]): str(parse_line(line)["sha256"]) for line in full_chain}
    checkpoint_file = tmp_path / "journal.checkpoint"
    ahead_generation = len(full_chain)
    write_checkpoint(
        checkpoint_file, _KEYRING, ahead_generation, shas[ahead_generation], instance_id,
        sha256_at_generation=shas.get, contrasted_after=0,
    )
    real_write_checkpoint = journal_import_module.write_checkpoint

    def failing_reseed(path, keyring, last_generation, last_sha256, instance, **kwargs):
        if leave_contradicting:
            real_write_checkpoint(
                path, keyring, last_generation, "f" * 64, instance,
                sha256_at_generation=lambda _generation: None, contrasted_after=0,
            )

    monkeypatch.setattr(journal_import_module, "write_checkpoint", failing_reseed)
    result = await import_journal_export(
        owner,
        _write_export(tmp_path, exported),
        _export_block(instance_id, exported),
        _KEYRING,
        journal_path(tmp_path),
        checkpoint_file,
        accept_journal_loss=True,
        acknowledged_records_lost=len(full_chain) - len(exported),
    )
    return result, checkpoint_file


async def test_a_contradicting_checkpoint_left_by_the_import_makes_the_real_startup_refuse(
    engines, test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, _ = engines
    result, checkpoint_file = await _import_with_failed_reseed(owner, tmp_path, monkeypatch, leave_contradicting=True)

    assert (result.checkpoint_reseeded, result.checkpoint_left_contradicting) == (False, True)
    monkeypatch.setattr(startup, "security_journal_directory", lambda: tmp_path)
    # `match`: la negativa tiene que ser la del punto de control que NO cuadra con la linea (TAIL_REPLACED), no
    # cualquier otra de las que el arranque puede dar.
    with pytest.raises(JournalStartupRefused, match="se reescribio"):
        await startup.verify_security_journal(test_db_env, _KEYRING, checkpoint_file)


async def test_an_absent_checkpoint_left_by_the_import_does_not_make_the_real_startup_refuse(
    engines, test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, _ = engines
    result, checkpoint_file = await _import_with_failed_reseed(owner, tmp_path, monkeypatch, leave_contradicting=False)

    assert (result.checkpoint_reseeded, result.checkpoint_left_contradicting) == (False, False)
    assert not checkpoint_file.exists()
    monkeypatch.setattr(startup, "security_journal_directory", lambda: tmp_path)
    await startup.verify_security_journal(test_db_env, _KEYRING, checkpoint_file)
