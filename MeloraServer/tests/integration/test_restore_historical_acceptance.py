"""Aceptacion de `melora restore-historical` de punta a punta (M25 P9 pieza T1).

Base antigua, diario mas nuevo, todo el disco en `tmp_path`: la orden se aplica (`_read_resurrection_state` +
`_apply_resurrection`, que son lo que la orden llama tras sus confirmaciones) y despues corre la reconciliacion que
correria `api` al arrancar. NO se llama a `_restore_historical` entera: pide `input()`, cuenta conexiones de los roles
de aplicacion de la base y arranca su propio `asyncio.run`, que no cabe dentro de una prueba asincrona; sus
confirmaciones y salidas las cubre `tests/unit/test_restore_historical_command.py`.

Escenario: dos cuentas con un `user_deleted` vigente en el diario, A (elegida) y B (no elegida). A ademas tiene un
`user_enabled` POSTERIOR al contador de la base: es lo que el paso 4B reaplicaria como `active` si la orden no
hubiera anexado su `user_disabled` (D-93). Lo que se afirma esta en `_assert_*` de abajo.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.tombstone import compute_subject_digest, generate_pseudonym
from melora.backup.reconciliation_verify import verify_no_residue
from melora.entrypoints import api_entrypoint, cli
from melora.platform import config as platform_config
from melora.platform.config import Settings
from melora.platform.security_journal import startup
from melora.platform.security_journal.reconcile import read_effective_records
from melora.platform.security_journal.writer import journal_path
from tests.integration.test_restore_scenario_end_to_end import (  # noqa: F401  (owner_engine es un fixture)
    _DELETED_AT,
    _KEYRING,
    _insert_user,
    owner_engine,
)
from tests.support.mirror_journal import SyntheticEntry, build_chain_lines, default_synthetic_entry, read_mirror_rows

pytestmark = pytest.mark.asyncio


def _tombstone_payload(user_id: uuid.UUID) -> dict[str, object]:
    return {
        "id": str(uuid.uuid4()),
        "subject_digest": compute_subject_digest(_KEYRING, user_id).hex(),
        "digest_key_version": 1,
        "pseudonym": generate_pseudonym(),
        "deleted_at": _DELETED_AT,
    }


async def _count(owner: AsyncEngine, sql: str, params: dict[str, object]) -> int:
    async with owner.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def test_restore_historical_spares_the_chosen_account_and_purges_the_other(
    owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = owner_engine
    survivor_id, chosen_id, other_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    chosen_username = f"rh-chosen-{chosen_id.hex[:8]}"
    chosen_digest = compute_subject_digest(_KEYRING, chosen_id)
    other_digest = compute_subject_digest(_KEYRING, other_id)
    chosen_tombstone = _tombstone_payload(chosen_id)
    other_tombstone = _tombstone_payload(other_id)

    async with owner.connect() as conn:
        state = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        mirror_rows = await read_mirror_rows(conn, state.journal_generation)
    assert state.journal_generation >= 1, "el diario de melora_c_ci no esta inicializado"

    await _insert_user(owner, survivor_id, f"rh-survivor-{survivor_id.hex[:8]}", make_owner_if_none=True)
    await _insert_user(owner, chosen_id, chosen_username)
    await _insert_user(owner, other_id, f"rh-other-{other_id.hex[:8]}")

    # Lineas que el espejo (la base restaurada) no tiene, en este orden. El contador queda POR DETRAS de la cola.
    first_new = state.journal_generation + 1
    total = state.journal_generation + 3

    def synthetic(generation: int) -> SyntheticEntry:
        if generation == first_new:
            return "user_enabled", chosen_digest, 1, {}
        if generation == first_new + 1:
            return "user_deleted", chosen_digest, 1, {"tombstone": chosen_tombstone}
        if generation == first_new + 2:
            return "user_deleted", other_digest, 1, {"tombstone": other_tombstone}
        return default_synthetic_entry(generation)

    lines = build_chain_lines(state.instance_id, mirror_rows, total, synthetic)
    journal_file = journal_path(tmp_path)
    # `write_bytes`: `write_text` traduce el salto a CRLF en Windows y el diario exige `\n` exacto.
    journal_file.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    for module in (startup, api_entrypoint, platform_config):
        monkeypatch.setattr(module, "security_journal_directory", lambda: tmp_path, raising=False)
    monkeypatch.setattr(startup, "default_checkpoint_file", lambda: tmp_path / "journal.checkpoint")

    try:
        # --- la orden: lo que hace tras sus confirmaciones, eligiendo solo A
        instance_id, candidates = await cli._read_resurrection_state(test_db_env, _KEYRING)
        assert str(instance_id) == str(state.instance_id)
        assert {candidate.username for candidate in candidates} >= {chosen_username}
        chosen = [candidate for candidate in candidates if candidate.username == chosen_username]
        assert len(chosen) == 1, "la cuenta elegida debe aparecer una sola vez como candidata"
        assert len(candidates) >= 2, "la cuenta no elegida tambien tiene que ser candidata, o la prueba no distingue"

        progress = cli._ResurrectionProgress()
        written = await cli._apply_resurrection(test_db_env, _KEYRING, chosen, progress)
        assert progress.journal_written is True
        assert written == 1, "una linea de override por version de clave"
        status_before_reconciliation = await _scalar_text(
            owner, "SELECT status FROM app_user WHERE id = :i", {"i": chosen_id}
        )
        assert status_before_reconciliation == "disabled", "la orden misma deja la cuenta elegida desactivada"

        # La orden ya dejo la fila `disabled`, asi que, tal cual, la asercion final (2.) pasaria aunque el arreglo
        # D-93 no existiera. Se vuelve a `active` JUSTO antes de reconciliar: asi lo unico que puede dejarla
        # `disabled` es el 4B aplicando la linea `user_disabled` que la orden anexo al diario.
        async with owner.begin() as conn:
            await conn.execute(text("UPDATE app_user SET status = 'active' WHERE id = :i"), {"i": chosen_id})
        assert await _scalar_text(owner, "SELECT status FROM app_user WHERE id = :i", {"i": chosen_id}) == "active"

        # --- lo que hace `api` al arrancar: verificar y abrir la compuerta. `_require_open_restore_gate` es quien
        # EJECUTA la reconciliacion (`run_reconciliation`) y reevalua; llamar a `run_reconciliation` despues devolveria
        # `not_needed`. Si la compuerta no abre, esta llamada lanza.
        await startup.verify_security_journal(test_db_env, _KEYRING, startup.default_checkpoint_file())
        await api_entrypoint._require_open_restore_gate(test_db_env, _KEYRING)

        # 1. La elegida NO se purga; la no elegida SI.
        remaining = await _remaining_users(owner, [survivor_id, chosen_id, other_id])
        assert remaining == {survivor_id, chosen_id}, "la elegida debe sobrevivir y la no elegida debe purgarse"
        assert await _count(owner, "SELECT count(*) FROM user_tombstone WHERE subject_digest = :d", {"d": other_digest}) >= 1, (
            "la no elegida debe quedar como tombstone restaurado"
        )
        assert await _count(owner, "SELECT count(*) FROM user_tombstone WHERE subject_digest = :d", {"d": chosen_digest}) == 0, (
            "la elegida no debe tener tombstone: el override lo anula"
        )

        # 2. D-93: la fila se puso `active` antes de reconciliar, asi que `disabled` aqui solo puede venir del 4B
        # aplicando la linea `user_disabled` del diario (si no, el `user_enabled` posterior la dejaria `active`).
        final_status = await _scalar_text(owner, "SELECT status FROM app_user WHERE id = :i", {"i": chosen_id})
        assert final_status == "disabled", "el 4B volvio a activar a la cuenta resucitada: falta su user_disabled (D-93)"

        # 3. El paso 7 pasa, medido aparte contra el estado final (si fallara, la reconciliacion no habria cerrado).
        records = read_effective_records(journal_file, _KEYRING)
        async with owner.connect() as conn:
            await verify_no_residue(conn, _KEYRING, records)
            await conn.rollback()

        # 4. La reconciliacion cierra: ficha en reposo, sin paso fallido, con marca de cierre.
        async with owner.connect() as conn:
            reconciliation = (await conn.execute(text(
                "SELECT state, failed_step, last_reconciled_at FROM restore_reconciliation WHERE id = 1"))).one()
        assert reconciliation.state == "idle"
        assert reconciliation.failed_step is None
        assert reconciliation.last_reconciled_at is not None
    finally:
        async with owner.begin() as conn:
            await conn.execute(text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": [survivor_id, chosen_id, other_id]})
            # El espejo es append-only y la fila del `user_deleted` reproducido referencia al tombstone por FK: cada
            # ejecucion deja filas en `user_tombstone` y en el espejo de la base de pruebas. Es aceptado y esta prueba no
            # depende de empezar vacia (mismo criterio que `test_restore_scenario_end_to_end`).
            await conn.execute(
                text("DELETE FROM user_tombstone t WHERE t.subject_digest = ANY(:d) "
                     "AND NOT EXISTS (SELECT 1 FROM security_journal_entry e WHERE e.tombstone_id = t.id)"),
                {"d": [chosen_digest, other_digest]},
            )


async def _scalar_text(owner: AsyncEngine, sql: str, params: dict[str, object]) -> str:
    async with owner.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def _remaining_users(owner: AsyncEngine, user_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    async with owner.connect() as conn:
        found = await conn.execute(text("SELECT id FROM app_user WHERE id = ANY(:ids)"), {"ids": user_ids})
        return {found_id for (found_id,) in found}
