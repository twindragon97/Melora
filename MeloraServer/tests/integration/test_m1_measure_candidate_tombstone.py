"""ANDAMIO DE MEDIDA (M25 P9 pieza M1): imprime, no afirma. Se lanza con `-s`.

Mide el estado en que correria `restore-historical`: base antigua, diario por delante, candidato a resucitar
(fila de `app_user` presente y un `user_deleted` en el diario). No toca `src/`. Reutiliza el escenario de
`test_restore_scenario_end_to_end`.

Las ordenes `print` con prefijo `M1|` son el entregable; las pruebas solo fallan si el andamio se rompe.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.tombstone import compute_subject_digest, generate_pseudonym
from melora.entrypoints import api_entrypoint
from melora.platform.config import Settings
from melora.platform.security_journal import startup
from melora.platform.security_journal.reconcile import (
    append_missing_tombstones,
    read_effective_records,
    read_journal_fields,
    restore_tombstones,
    stage_tombstones_overridden,
)
from melora.platform.security_journal.writer import (
    ReconciliationFlush,
    ServiceFlush,
    flush,
    journal_path,
    stage,
)
from tests.integration.test_restore_scenario_end_to_end import (  # noqa: F401  (owner_engine es un fixture)
    _DELETED_AT,
    _KEYRING,
    _insert_user,
    _write_journal_ahead,
    owner_engine,
)
from tests.support.mirror_journal import SyntheticEntry, build_chain_lines, default_synthetic_entry, read_mirror_rows

pytestmark = pytest.mark.asyncio


def say(label: str, value: object) -> None:
    print(f"M1| {label}: {value}")


async def _scalar(owner: AsyncEngine, sql: str, params: dict | None = None) -> object:
    async with owner.connect() as conn:
        return (await conn.execute(text(sql), params or {})).scalar_one()


async def _attempt(label: str, awaitable) -> object:
    try:
        result = await awaitable
    except BaseException as error:  # noqa: BLE001 - es un andamio de medida: se imprime lo que ocurra
        say(label, f"FALLA {type(error).__name__}: {str(error)[:400]}")
        return None
    say(label, f"PASA -> {result!r}")
    return result


async def test_measure_q1_to_q4(
    owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = owner_engine
    survivor_id, deleted_id = uuid.uuid4(), uuid.uuid4()
    digest = compute_subject_digest(_KEYRING, deleted_id)
    tombstone = {"id": str(uuid.uuid4()), "subject_digest": digest.hex(), "digest_key_version": 1,
                 "pseudonym": generate_pseudonym(), "deleted_at": _DELETED_AT}
    tombstone_id = uuid.UUID(tombstone["id"])
    async with owner.connect() as conn:
        state = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        mirror_rows = await read_mirror_rows(conn, state.journal_generation)
    await _insert_user(owner, survivor_id, f"m1-survivor-{survivor_id.hex[:8]}", make_owner_if_none=True)
    await _insert_user(owner, deleted_id, f"m1-deleted-{deleted_id.hex[:8]}")
    journal_file = journal_path(tmp_path)
    total = _write_journal_ahead(journal_file, state.instance_id, mirror_rows, state.journal_generation,
                                 deleted_id, tombstone)

    # ---- Q1
    say("Q1 candidato en app_user", await _scalar(owner, "SELECT count(*) FROM app_user WHERE id = :i", {"i": deleted_id}))
    say("Q1 user_tombstone por id", await _scalar(owner, "SELECT count(*) FROM user_tombstone WHERE id = :i", {"i": tombstone_id}))
    say("Q1 user_tombstone por digest", await _scalar(owner, "SELECT count(*) FROM user_tombstone WHERE subject_digest = :d", {"d": digest}))
    say("Q1 user_tombstone total (base compartida)", await _scalar(owner, "SELECT count(*) FROM user_tombstone"))

    # ---- Q2
    h_db = await _scalar(owner, "SELECT journal_generation FROM security_journal_state")
    fields = read_journal_fields(journal_file)
    say("Q2 journal_generation (base)", h_db)
    say("Q2 ultima generacion del fichero", fields[-1]["generation"])
    say("Q2 filas del espejo por encima de H", await _scalar(owner, "SELECT count(*) FROM security_journal_entry WHERE generation > :g", {"g": h_db}))
    say("Q2 pendientes (journaled_at NULL)", await _scalar(owner, "SELECT count(*) FROM security_journal_entry WHERE journaled_at IS NULL"))
    assert fields[-1]["generation"] == total

    # ---- Q3: antes del paso 3, en transaccion que se deshace
    async def stage_helper_in_rolled_back_tx() -> object:
        async with owner.connect() as conn:
            try:
                return await stage_tombstones_overridden(conn, [tombstone_id])
            finally:
                await conn.rollback()

    await _attempt("Q3 stage_tombstones_overridden antes del paso 3", stage_helper_in_rolled_back_tx())

    async def raw_stage_in_rolled_back_tx() -> object:
        async with owner.connect() as conn:
            try:
                return await stage(conn, "tombstones_overridden", {"subject_digests": [digest.hex()]},
                                   tombstone_id=tombstone_id)
            finally:
                await conn.rollback()

    await _attempt("Q3 writer.stage directo (tombstone_id inexistente)", raw_stage_in_rolled_back_tx())

    async def raw_insert_fk() -> object:
        async with owner.connect() as conn:
            try:
                return (await conn.execute(text(
                    "INSERT INTO security_journal_entry (generation, kind, subject_digest, digest_key_version, "
                    "tombstone_id, payload, at) VALUES (:g, 'tombstones_overridden', :d, 1, :t, '{}'::jsonb, now())"),
                    {"g": h_db + 1, "d": digest, "t": tombstone_id})).rowcount
            finally:
                await conn.rollback()

    await _attempt("Q3 INSERT directo en el espejo con tombstone_id inexistente (FK)", raw_insert_fk())

    # ---- Q3 flush: no se puede anexar el candidato, asi que se mide el flush con una pendiente SUSTITUTA
    # (user_disabled del superviviente) para ver que hace cada politica cuando el fichero va por delante.
    async with owner.begin() as conn:
        surrogate_generation = await stage(conn, "user_disabled", {}, user_id=survivor_id)
    say("Q3 pendiente sustituta staged en generacion", surrogate_generation)
    say("Q3 flush ServiceFlush", "ver siguiente")
    await _attempt("Q3 flush(ServiceFlush)", flush(owner, journal_file, policy=ServiceFlush()))
    await _attempt("Q3 flush(ReconciliationFlush)", flush(owner, journal_file, policy=ReconciliationFlush(fields)))
    say("Q3 fichero tras flush: ultima generacion", read_journal_fields(journal_file)[-1]["generation"])
    say("Q3 pendientes tras flush", await _scalar(owner, "SELECT count(*) FROM security_journal_entry WHERE journaled_at IS NULL"))

    # ---- Q4: pasos 1 a 3 reales (el 3 exige estado 'running').
    # La sustituta ya ocupa la generacion H+1, asi que se reconstruye el fichero autentico (mismo escenario).
    async with owner.connect() as conn:
        state2 = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        mirror_rows2 = await read_mirror_rows(conn, state2.journal_generation)
    journal_file.unlink()
    _write_journal_ahead(journal_file, state2.instance_id, mirror_rows2, state2.journal_generation,
                         deleted_id, tombstone)
    fields2 = read_journal_fields(journal_file)
    say("Q4 H (base) / J (fichero) tras reconstruir", f"{state2.journal_generation} / {fields2[-1]['generation']}")
    records = read_effective_records(journal_file, _KEYRING)
    say("Q4 paso 1 registros vigentes", len(records))
    say("Q4 paso 2 append_missing_tombstones", await append_missing_tombstones(owner, journal_file))
    async with owner.begin() as conn:
        await conn.execute(text(
            "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'm1', "
            "lease_expires_at = now() + interval '5 minutes', heartbeat_at = now() WHERE id = 1"))
        restored = await restore_tombstones(conn, records)
    say("Q4 paso 3 restore_tombstones", restored)
    say("Q4 user_tombstone por id tras paso 3", await _scalar(owner, "SELECT count(*) FROM user_tombstone WHERE id = :i", {"i": tombstone_id}))
    say("Q4 candidato sigue en app_user tras paso 3", await _scalar(owner, "SELECT count(*) FROM app_user WHERE id = :i", {"i": deleted_id}))

    async def stage_helper_committed() -> object:
        async with owner.begin() as conn:
            return await stage_tombstones_overridden(conn, [tombstone_id])

    staged = await _attempt("Q4 stage_tombstones_overridden tras paso 3 (COMMIT)", stage_helper_committed())
    say("Q4 contador de la base tras stage", await _scalar(owner, "SELECT journal_generation FROM security_journal_state"))
    say("Q4 pendientes", await _scalar(owner, "SELECT count(*) FROM security_journal_entry WHERE journaled_at IS NULL"))
    if staged:
        await _attempt("Q4 flush(ServiceFlush)", flush(owner, journal_file, policy=ServiceFlush()))
        await _attempt("Q4 flush(ReconciliationFlush)", flush(owner, journal_file, policy=ReconciliationFlush(fields2)))
        say("Q4 fichero tras flush: ultima generacion", read_journal_fields(journal_file)[-1]["generation"])

    # La limpieza de usuarios la hace Q5 / la base compartida; el candidato se borra aqui.
    async with owner.begin() as conn:
        await conn.execute(text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": [survivor_id, deleted_id]})


async def test_measure_q5_overridden_candidate(
    owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = owner_engine
    survivor_id, candidate_id = uuid.uuid4(), uuid.uuid4()
    digest = compute_subject_digest(_KEYRING, candidate_id)
    tombstone = {"id": str(uuid.uuid4()), "subject_digest": digest.hex(), "digest_key_version": 1,
                 "pseudonym": generate_pseudonym(), "deleted_at": _DELETED_AT}
    async with owner.connect() as conn:
        state = (await conn.execute(text("SELECT journal_generation, instance_id FROM security_journal_state"))).one()
        mirror_rows = await read_mirror_rows(conn, state.journal_generation)
    await _insert_user(owner, survivor_id, f"m1-survivor-{survivor_id.hex[:8]}", make_owner_if_none=True)
    await _insert_user(owner, candidate_id, f"m1-cand-{candidate_id.hex[:8]}")
    total = state.journal_generation + 2

    def synthetic(generation: int) -> SyntheticEntry:
        if generation == total - 1:
            return "user_deleted", digest, 1, {"tombstone": tombstone}
        if generation == total:
            return "tombstones_overridden", digest, 1, {"subject_digests": [digest.hex()]}
        return default_synthetic_entry(generation)

    lines = build_chain_lines(state.instance_id, mirror_rows, total, synthetic)
    journal_path(tmp_path).write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    try:
        for module in (startup, api_entrypoint):
            monkeypatch.setattr(module, "security_journal_directory", lambda: tmp_path, raising=False)
        monkeypatch.setattr(startup, "default_checkpoint_file", lambda: tmp_path / "journal.checkpoint")
        say("Q5 registros vigentes (digest superado)", len(read_effective_records(journal_path(tmp_path), _KEYRING)))
        await startup.verify_security_journal(test_db_env, _KEYRING, startup.default_checkpoint_file())
        await api_entrypoint._require_open_restore_gate(test_db_env, _KEYRING)
        await _attempt("Q5 initialize_security_journal (reconciliacion)", startup.initialize_security_journal(test_db_env, _KEYRING))
        async with owner.connect() as conn:
            row = (await conn.execute(text("SELECT status FROM app_user WHERE id = :i"), {"i": candidate_id})).one_or_none()
            tomb = (await conn.execute(text("SELECT count(*) FROM user_tombstone WHERE subject_digest = :d"), {"d": digest})).scalar_one()
            rec = (await conn.execute(text("SELECT state, last_reconciled_at IS NOT NULL AS done, failed_step FROM restore_reconciliation WHERE id = 1"))).one()
        say("Q5 fila del candidato tras reconciliar (status, disabled_at)", None if row is None else row.status)
        say("Q5 user_tombstone del digest", tomb)
        say("Q5 restore_reconciliation", tuple(rec))
    finally:
        async with owner.begin() as conn:
            await conn.execute(text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": [survivor_id, candidate_id]})
