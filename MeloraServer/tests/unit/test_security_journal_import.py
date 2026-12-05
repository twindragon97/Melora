"""Importacion de una exportacion del diario (M25 P9 S5a, ADR-0044 decision 7). Nucleo sincrono, sin base."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from melora.platform.keyring import Keyring
from melora.platform.security_journal.checkpoint import (
    CHECKPOINT_FORMAT_VERSION,
    CheckpointState,
    checkpoint_mac,
    read_checkpoint,
    set_aside_superseded_checkpoint,
    write_checkpoint,
)
from melora.platform.security_journal.format import GENESIS_PREV, build_line, parse_line, validate_chain
from melora.platform.security_journal.reconcile import (
    append_overridden_to_journal,
    effective_user_deleted,
    read_effective_records,
)
from melora.platform.security_journal import journal_import as journal_import_module
from melora.platform.security_journal.journal_import import (
    _cross_check_against_mirror,
    _read_export_and_mirror,
    _reject_conflicting_pseudonyms,
    _validate_export_shape,
    FRESHNESS_LIMIT,
    JournalImportError,
    JournalImportResult,
    JournalImportRestoreFailed,
    import_journal_export,
    import_journal_from_rows,
    validate_journal_import_from_rows,
)
from melora.platform.security_journal.restore_pending import RestoreGateClosedWitness, close_restore_gate
from melora.platform.security_journal.restore_pending import RestoreStateNotLeftPending
from melora.platform.security_journal.startup import JournalStartupRefused, MirrorState, verify_checkpoint_against_tail
from melora.platform.security_journal.writer import (
    JournalAlreadyHasContent,
    JournalWrittenButNotClosed,
    _ExclusiveFileLock,
    read_journal_tail,
    write_new_journal,
)
from tests.support.forged_journal_line import forged_line
from tests.support.recording_engine import RecordingEngine

INSTANCE = "0b1f4c52-7d0e-4c3a-9a55-3f6a1d2e8b90"
OTHER_INSTANCE = "7c2d9e10-1a2b-4c3d-8e4f-5a6b7c8d9e0f"
KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
START = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)
PSEUDONYM_A = "deleted-user:01ARZ3NDEKTSV4RRFFQ69G5FAV"
PSEUDONYM_B = "deleted-user:01ARZ3NDEKTSV4RRFFQ69G5FAW"


def entry_fields(generation: int, subject_byte: int | None = None, pseudonym: str | None = None) -> dict[str, Any]:
    if generation == 1:
        return {"kind": "journal_initialized", "subject_digest": None, "digest_key_version": None, "payload": {}}
    digest = bytes([subject_byte or generation]) * 32
    if pseudonym is not None:
        return {
            "kind": "user_deleted",
            "subject_digest": digest,
            "digest_key_version": 1,
            "payload": {"tombstone": {"pseudonym": pseudonym}},
        }
    return {"kind": "user_disabled", "subject_digest": digest, "digest_key_version": 1, "payload": {"n": generation}}


def mirror_entries(count: int) -> list[SimpleNamespace]:
    return [
        SimpleNamespace(generation=generation, at=START + timedelta(minutes=generation), **entry_fields(generation))
        for generation in range(1, count + 1)
    ]


def journal_lines(count: int, instance: str = INSTANCE) -> list[str]:
    lines: list[str] = []
    previous = GENESIS_PREV
    for generation in range(1, count + 1):
        line, previous = build_line(
            instance_id=instance,  # type: ignore[arg-type]
            generation=generation,
            at=START + timedelta(minutes=generation),
            prev=previous,
            **entry_fields(generation),
        )
        lines.append(line)
    return lines


def block_for(lines: list[str], keyring: Keyring = KEYRING, key_version: int = 1) -> dict[str, Any]:
    last_generation, last_sha256 = validate_chain(lines)
    return {
        "file": "journal.jsonl",
        "lines": len(lines),
        "last_generation": last_generation,
        "last_sha256": last_sha256,
        "key_version": key_version,
        "mac": checkpoint_mac(keyring, last_generation, last_sha256, key_version, INSTANCE),
    }


def run_import(
    destination: Path,
    lines: list[str],
    block: dict[str, Any],
    *,
    mirror_count: int = 5,
    rows: list[SimpleNamespace] | None = None,
    keyring: Keyring = KEYRING,
    state: MirrorState | None = None,
    checkpoint_file: Path | None = None,
    accept_journal_loss: bool = False,
    acknowledged_records_lost: int | None = None,
) -> JournalImportResult:
    return import_journal_from_rows(
        state or MirrorState(INSTANCE, mirror_count, mirror_count),
        mirror_entries(mirror_count) if rows is None else rows,
        lines,
        block,
        keyring,
        destination,
        # Por defecto, la maquina limpia: un punto de control que no existe (volumen `keyring` nuevo).
        checkpoint_file if checkpoint_file is not None else destination.parent.parent / "keyring" / "absent.json",
        accept_journal_loss=accept_journal_loss,
        acknowledged_records_lost=acknowledged_records_lost,
        restore_gate_closed=closed_gate(),
    )


def closed_gate() -> RestoreGateClosedWitness:
    """El testigo por la unica via legitima: cerrando la compuerta contra un motor falso."""
    return asyncio.run(close_restore_gate(RecordingEngine([])))  # type: ignore[arg-type]


def plant_checkpoint(path: Path, generation: int, sha256: str = "a" * 64) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_checkpoint(
        path, KEYRING, generation, sha256, INSTANCE, sha256_at_generation=lambda _generation: None, contrasted_after=0
    )


def plant_generation_zero_checkpoint(path: Path, sha256: str) -> None:
    """Siembra a mano, sin `write_checkpoint`, un punto de control de la generacion 0.

    Esta version SE NIEGA a escribir ese punto de control (`write_checkpoint` lanza con `last_generation < 1`),
    asi que no se puede sembrar por la via real. La prueba sigue valiendo porque el arranque puede ENCONTRARSE un
    fichero asi, escrito por una version anterior o por un fallo, y tiene que aguantarlo. Y `LINE_MISSING` SOLO se
    alcanza con la generacion 0: con el `lambda` de la importacion (guarda `1 <= g <= len(lines)`), para cualquier
    generacion entre 1 y la ultima la linea existe y el sha nunca es `None`; por eso la siembra es esta y no otra.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    key_version = KEYRING.active_version
    content = {
        "v": CHECKPOINT_FORMAT_VERSION,
        "instance_id": INSTANCE,
        "key_version": key_version,
        "last_generation": 0,
        "last_sha256": sha256,
        "mac": checkpoint_mac(KEYRING, 0, sha256, key_version, INSTANCE),
    }
    path.write_bytes(json.dumps(content, sort_keys=True).encode("utf-8"))


@pytest.fixture
def destination(tmp_path: Path) -> Path:
    return tmp_path / "instance" / "journal.jsonl"


@pytest.fixture
def checkpoint_file(tmp_path: Path) -> Path:
    return tmp_path / "keyring" / "checkpoint.json"


def assert_nothing_written(destination: Path) -> None:
    assert not destination.exists() or destination.stat().st_size == 0


def test_happy_path_writes_the_export_and_states_the_freshness_limit(destination: Path) -> None:
    lines = journal_lines(7)

    result = run_import(destination, lines, block_for(lines), mirror_count=5)

    assert destination.read_text(encoding="utf-8") == "\n".join(lines) + "\n"
    assert (result.lines_imported, result.last_generation) == (7, 7)
    assert (result.mirror_cross_checked_through, result.lines_beyond_mirror) == (5, 2)
    assert result.mac_verified is True
    assert result.freshness_proven is False
    assert result.freshness_limit == FRESHNESS_LIMIT


def test_happy_path_with_an_empty_mirror_crosses_nothing(destination: Path) -> None:
    lines = journal_lines(3)

    result = run_import(destination, lines, block_for(lines), rows=[], state=MirrorState(INSTANCE, 0, None))

    assert (result.mirror_cross_checked_through, result.lines_beyond_mirror) == (0, 3)
    assert destination.exists()


def test_broken_chain_writes_nothing(destination: Path) -> None:
    lines = journal_lines(5)
    del lines[2]

    with pytest.raises(JournalImportError, match="cadena de la exportacion no es valida"):
        run_import(destination, lines, block_for(journal_lines(5)))
    assert_nothing_written(destination)


def test_instance_that_is_not_the_mirrors_writes_nothing(destination: Path) -> None:
    lines = journal_lines(5, instance=OTHER_INSTANCE)

    with pytest.raises(JournalImportError, match="otra instancia"):
        run_import(destination, lines, block_for(lines))
    assert_nothing_written(destination)


def test_two_distinct_records_with_the_same_generation_write_nothing(destination: Path) -> None:
    lines = journal_lines(4)
    forged, _ = build_line(
        instance_id=INSTANCE,  # type: ignore[arg-type]
        generation=3,
        at=START,
        prev=json.loads(lines[1])["sha256"],
        **entry_fields(3, subject_byte=99),
    )
    lines.insert(3, forged)

    with pytest.raises(JournalImportError, match="dos registros distintos para la generacion 3"):
        run_import(destination, lines, block_for(journal_lines(4)))
    assert_nothing_written(destination)


def test_two_pseudonyms_for_the_same_digest_write_nothing(destination: Path) -> None:
    lines: list[str] = []
    previous = GENESIS_PREV
    for generation, pseudonym in ((1, None), (2, PSEUDONYM_A), (3, PSEUDONYM_B)):
        line, previous = build_line(
            instance_id=INSTANCE,  # type: ignore[arg-type]
            generation=generation,
            at=START + timedelta(minutes=generation),
            prev=previous,
            **entry_fields(generation, subject_byte=None if generation == 1 else 7, pseudonym=pseudonym),
        )
        lines.append(line)

    with pytest.raises(JournalImportError, match="dos seudonimos distintos"):
        run_import(destination, lines, block_for(lines), rows=[], state=MirrorState(INSTANCE, 0, None))
    assert_nothing_written(destination)


SUBJECT_DIGEST = bytes([7]) * 32


def deleted_entry_fields(pseudonym: str) -> dict[str, Any]:
    """Un `user_deleted` con el `payload["tombstone"]` completo que escribe el borrado real (`_tombstone_values`)."""
    return {
        "kind": "user_deleted",
        "subject_digest": SUBJECT_DIGEST,
        "digest_key_version": 1,
        "payload": {
            "tombstone": {
                "id": "00000000-0000-0000-0000-000000000007",
                "subject_digest": SUBJECT_DIGEST.hex(),
                "digest_key_version": 1,
                "pseudonym": pseudonym,
                "deleted_at": "2026-11-20T00:00:00+00:00",
            }
        },
    }


def export_of_a_subject_deleted_twice(tmp_path: Path, *, overridden_between: bool) -> list[str]:
    """Gen 1 `journal_initialized`, gen 2 borrado (seudonimo A), [gen 3 anulacion REAL], borrado del mismo sujeto (B).

    La anulacion la escribe el productor real (`append_overridden_to_journal`); las demas lineas, `build_line`.
    """
    journal_file = tmp_path / "export.jsonl"
    first, previous = build_line(
        instance_id=INSTANCE, generation=1, at=START, prev=GENESIS_PREV, **entry_fields(1)  # type: ignore[arg-type]
    )
    second, previous = build_line(
        instance_id=INSTANCE,  # type: ignore[arg-type]
        generation=2,
        at=START + timedelta(minutes=2),
        prev=previous,
        **deleted_entry_fields(PSEUDONYM_A),
    )
    journal_file.write_bytes(f"{first}\n{second}\n".encode())
    if overridden_between:
        append_overridden_to_journal(journal_file, KEYRING, [2], instance_id=INSTANCE)
    written = journal_file.read_text(encoding="utf-8").splitlines()
    last = parse_line(written[-1])
    again, _ = build_line(
        instance_id=INSTANCE,  # type: ignore[arg-type]
        generation=last["generation"] + 1,
        at=START + timedelta(minutes=10),
        prev=last["sha256"],
        **deleted_entry_fields(PSEUDONYM_B),
    )
    return [*written, again]


def test_a_subject_deleted_again_after_an_override_imports_even_with_a_new_pseudonym(
    tmp_path: Path, destination: Path
) -> None:
    # `restore-historical` supera el primer borrado; al volver a borrar la cuenta resucitada el seudonimo es nuevo
    # y el sujeto el mismo. Las dos lineas `user_deleted` son legitimas: la primera ya no es vigente.
    lines = export_of_a_subject_deleted_twice(tmp_path, overridden_between=True)
    assert [parse_line(line)["kind"] for line in lines] == [
        "journal_initialized", "user_deleted", "tombstones_overridden", "user_deleted",
    ]

    result = run_import(destination, lines, block_for(lines), rows=[], state=MirrorState(INSTANCE, 0, None))

    assert result.lines_imported == 4
    assert destination.read_text(encoding="utf-8").splitlines() == lines


def test_two_pseudonyms_for_the_same_subject_without_an_override_between_them_still_reject(
    tmp_path: Path, destination: Path
) -> None:
    lines = export_of_a_subject_deleted_twice(tmp_path, overridden_between=False)

    with pytest.raises(JournalImportError, match="dos seudonimos distintos"):
        run_import(destination, lines, block_for(lines), rows=[], state=MirrorState(INSTANCE, 0, None))
    assert_nothing_written(destination)


def test_an_override_line_with_malformed_subject_digests_is_an_import_error_that_says_nothing_was_imported(
    destination: Path,
) -> None:
    lines: list[str] = []
    previous = GENESIS_PREV
    for generation, fields in (
        (1, entry_fields(1)),
        (
            2,
            {
                "kind": "tombstones_overridden",
                "subject_digest": SUBJECT_DIGEST,
                "digest_key_version": 1,
                "payload": {"subject_digests": "not-a-list"},
            },
        ),
    ):
        line, previous = build_line(
            instance_id=INSTANCE,  # type: ignore[arg-type]
            generation=generation,
            at=START + timedelta(minutes=generation),
            prev=previous,
            **fields,
        )
        lines.append(line)

    with pytest.raises(JournalImportError, match=r"anulacion \(tombstones_overridden\) mal formada.*no se importa nada") as raised:
        run_import(destination, lines, block_for(lines), rows=[], state=MirrorState(INSTANCE, 0, None))
    assert SUBJECT_DIGEST.hex() not in str(raised.value)
    assert_nothing_written(destination)


def test_effective_records_keep_both_deletions_without_an_override_and_only_the_later_with_one(
    tmp_path: Path,
) -> None:
    plain = export_of_a_subject_deleted_twice(tmp_path, overridden_between=False)
    plain_file = tmp_path / "plain.jsonl"
    plain_file.write_text("\n".join(plain) + "\n", encoding="utf-8")
    assert [record.generation for record in read_effective_records(plain_file, KEYRING)] == [2, 3]

    overridden = export_of_a_subject_deleted_twice(tmp_path, overridden_between=True)
    overridden_file = tmp_path / "overridden.jsonl"
    overridden_file.write_text("\n".join(overridden) + "\n", encoding="utf-8")
    records = read_effective_records(overridden_file, KEYRING)
    assert [record.generation for record in records] == [4]
    assert records[0].subject_digest == SUBJECT_DIGEST


def test_effective_user_deleted_returns_hex_fields_and_drops_what_a_later_override_supersedes(tmp_path: Path) -> None:
    lines = export_of_a_subject_deleted_twice(tmp_path, overridden_between=True)
    parsed = [parse_line(line) for line in lines]

    effective = effective_user_deleted(parsed)

    assert [fields["generation"] for fields in effective] == [4]
    assert effective[0]["subject_digest"] == SUBJECT_DIGEST.hex()
    assert effective_user_deleted(parsed[:2]) == [parsed[1]]


def test_a_line_that_does_not_recompute_from_its_mirror_row_writes_nothing(destination: Path) -> None:
    # Cadena y MAC validos (un operador con el llavero, o un volcado distinto): solo el espejo lo delata.
    lines = journal_lines(5)
    rows = mirror_entries(5)
    rows[3].payload = {"n": 4000}

    with pytest.raises(JournalImportError, match="La linea 4 .*no coincide con su fila del espejo"):
        run_import(destination, lines, block_for(lines), rows=rows)
    assert_nothing_written(destination)


def test_export_shorter_than_what_the_mirror_already_appended_writes_nothing(destination: Path) -> None:
    lines = journal_lines(3)

    with pytest.raises(JournalImportError, match="ya da por anexada la 5"):
        run_import(destination, lines, block_for(lines), mirror_count=5)
    assert_nothing_written(destination)


def test_mac_that_does_not_match_writes_nothing(destination: Path) -> None:
    lines = journal_lines(5)
    block = block_for(lines)
    block["mac"] = "0" * 64

    with pytest.raises(JournalImportError, match="El MAC de la exportacion no cuadra"):
        run_import(destination, lines, block)
    assert_nothing_written(destination)


def test_tail_truncation_the_chain_cannot_see_is_caught_by_the_mac(destination: Path) -> None:
    full = journal_lines(6)
    signed_block = block_for(full)
    truncated = full[:4]
    # Quien trunca tambien reescribe lo que SI puede reescribir: los campos del manifiesto, no el MAC.
    block = {**block_for(truncated), "mac": signed_block["mac"]}
    assert validate_chain(truncated)[0] == 4  # la cadena truncada es perfectamente valida

    with pytest.raises(JournalImportError, match="El MAC de la exportacion no cuadra con la generacion 4"):
        run_import(destination, truncated, block, mirror_count=3)
    assert_nothing_written(destination)


def test_missing_key_version_fails_closed_and_says_what_is_missing(destination: Path) -> None:
    lines = journal_lines(5)
    block = block_for(lines, key_version=1)
    block["key_version"] = 2

    with pytest.raises(JournalImportError, match="Falta la version 2 del llavero"):
        run_import(destination, lines, block)
    assert_nothing_written(destination)


def test_existing_destination_with_content_fails_closed_and_is_untouched(destination: Path) -> None:
    destination.parent.mkdir(parents=True)
    destination.write_text("vivo\n", encoding="utf-8")
    lines = journal_lines(5)

    with pytest.raises(JournalImportError, match="ya existe y no esta vacio"):
        run_import(destination, lines, block_for(lines))
    assert destination.read_text(encoding="utf-8") == "vivo\n"


def test_a_failure_after_the_fsync_propagates_written_but_not_closed_and_keeps_the_file(
    destination: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El diario ESTA escrito: la señal no se traga ni se convierte en `JournalImportError` («no se importo nada»)."""
    original_release = _ExclusiveFileLock.release

    def release_then_fail(self: _ExclusiveFileLock) -> None:
        original_release(self)
        raise OSError("fallo al soltar el cerrojo")

    monkeypatch.setattr(_ExclusiveFileLock, "release", release_then_fail)
    lines = journal_lines(5)

    with pytest.raises(JournalWrittenButNotClosed):
        run_import(destination, lines, block_for(lines))

    assert destination.read_text(encoding="utf-8") == "\n".join(lines) + "\n"


def test_checkpoint_ahead_of_the_export_rejects_says_how_many_are_missing_and_writes_nothing(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)

    with pytest.raises(JournalImportError) as raised:
        run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    message = str(raised.value)
    assert "generacion 9" in message and "a la 5" in message
    assert "faltan al menos 4 registros del diario, de cualquier clase, no necesariamente cuentas" in message
    assert "no es la mas reciente" in message
    assert "--accept-journal-loss" in message and "NO salta esta comprobacion" not in message
    assert "deleted-user" not in message
    assert not destination.exists()


def test_absent_checkpoint_does_not_reject_the_clean_machine_case(destination: Path, checkpoint_file: Path) -> None:
    lines = journal_lines(5)
    assert not checkpoint_file.exists()

    result = run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    assert destination.exists()
    assert result.checkpoint_state is CheckpointState.ABSENT
    assert result.checkpoint_generation is None


def test_unverifiable_checkpoint_does_not_reject_either(destination: Path, checkpoint_file: Path) -> None:
    lines = journal_lines(5)
    checkpoint_file.parent.mkdir(parents=True)
    checkpoint_file.write_text("no es json", encoding="utf-8")

    result = run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    assert destination.exists()
    assert result.checkpoint_state is CheckpointState.UNVERIFIABLE
    assert result.checkpoint_generation is None


@pytest.mark.parametrize("checkpoint_generation", [3, 5])
def test_checkpoint_behind_or_equal_to_the_export_imports(
    destination: Path, checkpoint_file: Path, checkpoint_generation: int
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=checkpoint_generation, sha256=json.loads(lines[checkpoint_generation - 1])["sha256"])

    result = run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    assert destination.exists()
    assert result.checkpoint_state is CheckpointState.USABLE
    assert result.checkpoint_generation == checkpoint_generation


def test_checkpoint_behind_but_contradicting_the_export_rejects_with_its_own_message(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=3, sha256="b" * 64)

    with pytest.raises(JournalImportError) as raised:
        run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    message = str(raised.value)
    assert "contradice la exportacion en la generacion 3" in message
    assert "no puede distinguir" in message and "manipulada" in message
    assert "faltan" not in message
    assert ("b" * 64) not in message and "deleted-user" not in message
    assert not destination.exists()


def superseded_files(checkpoint_file: Path) -> list[Path]:
    return sorted(checkpoint_file.parent.glob(f"{checkpoint_file.name}.superseded-g*"))


def test_accepting_the_loss_writes_sets_the_old_checkpoint_aside_and_the_startup_check_does_not_deny(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)

    result = run_import(
        destination, lines, block_for(lines), checkpoint_file=checkpoint_file,
        accept_journal_loss=True, acknowledged_records_lost=4,
    )

    assert destination.read_text(encoding="utf-8") == "\n".join(lines) + "\n"
    assert (result.checkpoint_set_aside, result.records_lost, result.checkpoint_generation) == (True, 4, 9)
    # La prueba que cierra la pieza: el comprobador REAL del arranque, no que el fichero se haya renombrado.
    reseeded = read_checkpoint(checkpoint_file, KEYRING, INSTANCE)
    verify_checkpoint_against_tail(
        MirrorState(INSTANCE, 5, 5), reseeded, read_journal_tail(destination), destination, checkpoint_file
    )
    assert (reseeded.state, reseeded.generation) == (CheckpointState.USABLE, 5)
    assert reseeded.sha256 == json.loads(lines[-1])["sha256"]
    [kept] = superseded_files(checkpoint_file)
    assert "superseded-g9-" in kept.name
    assert read_checkpoint(kept, KEYRING, INSTANCE).generation == 9, "el apartado conserva el fichero firmado"


def test_a_failed_reseed_is_not_a_failed_import_and_the_startup_check_tolerates_the_absent_checkpoint(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)

    def failing_write_checkpoint(*args: Any, **kwargs: Any) -> None:
        raise OSError("disco lleno")

    monkeypatch.setattr(
        "melora.platform.security_journal.journal_import.write_checkpoint", failing_write_checkpoint
    )

    result = run_import(
        destination, lines, block_for(lines), checkpoint_file=checkpoint_file,
        accept_journal_loss=True, acknowledged_records_lost=4,
    )

    assert destination.read_text(encoding="utf-8") == "\n".join(lines) + "\n"
    assert (result.checkpoint_reseeded, result.checkpoint_set_aside, result.records_lost) == (False, True, 4)
    assert any(record.levelname == "ERROR" and "OSError" in record.getMessage() for record in caplog.records)
    assert "disco lleno" not in caplog.text
    [kept] = superseded_files(checkpoint_file)
    assert kept.exists()
    absent = read_checkpoint(checkpoint_file, KEYRING, INSTANCE)
    assert absent.state is CheckpointState.ABSENT
    # El comprobador REAL del arranque: un punto de control ausente no niega.
    verify_checkpoint_against_tail(
        MirrorState(INSTANCE, 5, 5), absent, read_journal_tail(destination), destination, checkpoint_file
    )


JOURNAL_IMPORT_MODULE = "melora.platform.security_journal.journal_import"


def accept_loss_import(destination: Path, checkpoint_file: Path, lines: list[str]) -> JournalImportResult:
    return run_import(
        destination, lines, block_for(lines), checkpoint_file=checkpoint_file,
        accept_journal_loss=True, acknowledged_records_lost=4,
    )


def raising(error: BaseException) -> Any:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise error

    return fail


def assert_checkpoint_back_untouched(checkpoint_file: Path, original: bytes) -> None:
    assert checkpoint_file.read_bytes() == original
    assert superseded_files(checkpoint_file) == []


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (JournalAlreadyHasContent("destino con contenido"), JournalImportError),
        (OSError("disco lleno antes del fsync"), OSError),
    ],
)
def test_a_journal_that_was_not_written_gives_the_set_aside_checkpoint_back(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception, expected: type
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    original = checkpoint_file.read_bytes()
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.write_new_journal", raising(failure))

    with pytest.raises(expected):
        accept_loss_import(destination, checkpoint_file, lines)

    assert_checkpoint_back_untouched(checkpoint_file, original)
    assert not destination.exists()


def test_an_unlistable_directory_before_the_set_aside_fails_closed_and_imports_nothing(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    original = checkpoint_file.read_bytes()
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.incomplete_set_aside_refusal", lambda *_args: None)
    real_scandir = os.scandir

    def scandir_failing(path: Any = ".") -> Any:
        if Path(path) == checkpoint_file.parent:
            raise PermissionError("sin permiso de lectura")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir_failing)

    with pytest.raises(JournalImportError, match="No se pudo comprobar"):
        accept_loss_import(destination, checkpoint_file, lines)

    monkeypatch.setattr(os, "scandir", real_scandir)
    assert_checkpoint_back_untouched(checkpoint_file, original)
    assert not destination.exists()


def test_a_written_but_not_closed_journal_keeps_the_checkpoint_aside_and_the_startup_check_does_not_deny(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La contraprueba: revertir aqui dejaria un punto de control por delante de un diario bueno."""
    original_release = _ExclusiveFileLock.release

    def release_then_fail(self: _ExclusiveFileLock) -> None:
        original_release(self)
        raise OSError("fallo al soltar el cerrojo")

    monkeypatch.setattr(_ExclusiveFileLock, "release", release_then_fail)
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)

    with pytest.raises(JournalWrittenButNotClosed):
        accept_loss_import(destination, checkpoint_file, lines)

    monkeypatch.setattr(_ExclusiveFileLock, "release", original_release)  # la lectura de la cola tambien suelta
    assert destination.read_text(encoding="utf-8") == "\n".join(lines) + "\n"
    [kept] = superseded_files(checkpoint_file)
    assert read_checkpoint(kept, KEYRING, INSTANCE).generation == 9
    absent = read_checkpoint(checkpoint_file, KEYRING, INSTANCE)
    assert absent.state is CheckpointState.ABSENT
    verify_checkpoint_against_tail(
        MirrorState(INSTANCE, 5, 5), absent, read_journal_tail(destination), destination, checkpoint_file
    )


def test_a_raw_interrupt_before_the_journal_exists_gives_the_checkpoint_back(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    original = checkpoint_file.read_bytes()
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.write_new_journal", raising(KeyboardInterrupt()))

    with pytest.raises(KeyboardInterrupt):
        accept_loss_import(destination, checkpoint_file, lines)

    assert_checkpoint_back_untouched(checkpoint_file, original)


def test_an_interrupt_inside_the_set_aside_after_the_rename_gives_the_checkpoint_back(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La ventana: el `os.replace` ya ocurrio pero la funcion no llego a retornar, asi que el llamador no tiene la ruta."""
    real_set_aside = set_aside_superseded_checkpoint

    def rename_then_interrupt(path: Path, attested_generation: int) -> Path:
        real_set_aside(path, attested_generation)
        raise KeyboardInterrupt

    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    original = checkpoint_file.read_bytes()
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.set_aside_superseded_checkpoint", rename_then_interrupt)

    interrupted = False
    try:
        accept_loss_import(destination, checkpoint_file, lines)
    except KeyboardInterrupt:
        interrupted = True

    assert interrupted
    assert_checkpoint_back_untouched(checkpoint_file, original)
    assert not destination.exists()


def test_a_raw_interrupt_after_the_journal_was_written_keeps_the_checkpoint_aside(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def write_then_interrupt(journal_file: Path, journal_lines_: list[str]) -> None:
        write_new_journal(journal_file, journal_lines_)
        raise KeyboardInterrupt

    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.write_new_journal", write_then_interrupt)

    with pytest.raises(KeyboardInterrupt):
        accept_loss_import(destination, checkpoint_file, lines)

    assert destination.read_text(encoding="utf-8") == "\n".join(lines) + "\n"
    assert len(superseded_files(checkpoint_file)) == 1
    assert read_checkpoint(checkpoint_file, KEYRING, INSTANCE).state is CheckpointState.ABSENT


def test_a_failed_restore_is_reported_with_the_name_of_the_kept_file_and_logged(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.write_new_journal", raising(OSError("disco lleno")))
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.restore_superseded_checkpoint", raising(PermissionError("denegado")))

    with pytest.raises(JournalImportError) as raised:
        accept_loss_import(destination, checkpoint_file, lines)

    [kept] = superseded_files(checkpoint_file)
    assert kept.name in str(raised.value) and "NO se pudo devolver" in str(raised.value)
    assert "checkpoint_restore_failed" in caplog.text and "denegado" not in caplog.text


def test_after_a_reverted_first_attempt_the_second_still_rejects_without_the_flag_and_measures_with_it(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El dano que cierra la pieza: sin la reversion el segundo intento entra por «punto de control ausente»."""
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    with monkeypatch.context() as patched:
        patched.setattr(f"{JOURNAL_IMPORT_MODULE}.write_new_journal", raising(OSError("disco lleno")))
        with pytest.raises(OSError):
            accept_loss_import(destination, checkpoint_file, lines)

    with pytest.raises(JournalImportError, match="faltan al menos 4 registros"):
        run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)
    assert not destination.exists()

    result = accept_loss_import(destination, checkpoint_file, lines)
    assert (result.checkpoint_set_aside, result.records_lost) == (True, 4)


def test_an_acknowledgement_that_does_not_fit_rejects_even_without_a_usable_checkpoint(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    assert not checkpoint_file.exists()

    with pytest.raises(JournalImportError, match="no es el que mide la importacion"):
        run_import(
            destination, lines, block_for(lines), checkpoint_file=checkpoint_file,
            accept_journal_loss=True, acknowledged_records_lost=4,
        )

    assert not destination.exists()


def test_a_successful_reseed_reports_checkpoint_reseeded(destination: Path, checkpoint_file: Path) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)

    result = run_import(
        destination, lines, block_for(lines), checkpoint_file=checkpoint_file,
        accept_journal_loss=True, acknowledged_records_lost=4,
    )

    assert result.checkpoint_reseeded is True


def test_without_the_set_aside_the_startup_check_denies_with_tail_truncated(
    destination: Path, checkpoint_file: Path
) -> None:
    """Contraprueba de la mitad 2: el diario escrito pero con el punto de control viejo SI niega el arranque."""
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    write_new_journal(destination, list(lines))
    old = read_checkpoint(checkpoint_file, KEYRING, INSTANCE)

    with pytest.raises(JournalStartupRefused, match="le falta la cola"):
        verify_checkpoint_against_tail(
            MirrorState(INSTANCE, 5, 5), old, read_journal_tail(destination), destination, checkpoint_file
        )


def test_accepting_the_loss_without_a_checkpoint_ahead_changes_nothing(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=3, sha256=json.loads(lines[2])["sha256"])
    before = checkpoint_file.read_bytes()

    result = run_import(
        destination, lines, block_for(lines), checkpoint_file=checkpoint_file, accept_journal_loss=True
    )

    assert (result.checkpoint_set_aside, result.records_lost) == (False, 0)
    assert checkpoint_file.read_bytes() == before and not superseded_files(checkpoint_file)


@pytest.mark.parametrize(
    ("planted_generation", "planted_sha256", "message"),
    # El segundo `match` fija el VEREDICTO, no solo el rechazo: «no es contrastable» sale del `raise` de ARRASTRE
    # de `journal_import.py`, que atrapa cualquier veredicto que no sea TAIL_TRUNCATED ni TAIL_REPLACED. Con el
    # fragmento corto, este caso seguiria verde si el veredicto dejara de ser LINE_MISSING -- y justo esta prueba
    # cambio de siembra, asi que hacia falta comprobar que sigue produciendo el mismo. El mensaje interpola
    # `verdict.value`, que es lo que permite fijarlo.
    [(3, "b" * 64, "contradice la exportacion"), (0, "a" * 64, r"no es contrastable con la exportacion \(line_missing\)")],
    ids=["tail_replaced", "line_missing"],
)
def test_the_flag_does_not_excuse_a_contradiction_or_a_missing_line(
    destination: Path, checkpoint_file: Path, planted_generation: int, planted_sha256: str, message: str
) -> None:
    lines = journal_lines(5)
    if planted_generation == 0:
        plant_generation_zero_checkpoint(checkpoint_file, planted_sha256)
    else:
        plant_checkpoint(checkpoint_file, generation=planted_generation, sha256=planted_sha256)
    before = checkpoint_file.read_bytes()

    with pytest.raises(JournalImportError, match=message):
        run_import(
            destination, lines, block_for(lines), checkpoint_file=checkpoint_file,
            accept_journal_loss=True, acknowledged_records_lost=None,
        )

    assert not destination.exists()
    assert checkpoint_file.read_bytes() == before and not superseded_files(checkpoint_file)


def test_an_acknowledged_number_that_does_not_match_rejects_without_touching_anything(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    before = checkpoint_file.read_bytes()

    with pytest.raises(JournalImportError, match=r"\(3\) no es el que mide la importacion \(4\)"):
        run_import(
            destination, lines, block_for(lines), checkpoint_file=checkpoint_file,
            accept_journal_loss=True, acknowledged_records_lost=3,
        )

    assert not destination.exists()
    assert checkpoint_file.read_bytes() == before and not superseded_files(checkpoint_file)


def test_a_failed_set_aside_aborts_before_writing_the_journal(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    before = checkpoint_file.read_bytes()

    def refuse(source: Any, target: Any) -> None:
        raise PermissionError("volumen de solo lectura")

    monkeypatch.setattr("melora.platform.security_journal.checkpoint.os.replace", refuse)

    with pytest.raises(JournalImportError, match="No se pudo apartar"):
        run_import(
            destination, lines, block_for(lines), checkpoint_file=checkpoint_file,
            accept_journal_loss=True, acknowledged_records_lost=4,
        )

    assert not destination.exists(), "la exportacion no se gasta si el apartado falla"
    assert checkpoint_file.read_bytes() == before


def test_without_the_flag_a_checkpoint_ahead_still_rejects_and_touches_nothing(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    before = checkpoint_file.read_bytes()

    with pytest.raises(JournalImportError, match="faltan al menos 4 registros"):
        run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    assert not destination.exists()
    assert checkpoint_file.read_bytes() == before and not superseded_files(checkpoint_file)


def test_failure_messages_carry_no_digests_or_pseudonyms(destination: Path) -> None:
    lines = journal_lines(5)
    rows = mirror_entries(5)
    rows[3].payload = {"n": 4000}

    with pytest.raises(JournalImportError) as raised:
        run_import(destination, lines, block_for(lines), rows=rows)
    message = str(raised.value)
    assert (bytes([4]) * 32).hex() not in message
    assert "deleted-user" not in message


def validate_only(destination: Path, checkpoint_file: Path, lines: list[str], **overrides: Any) -> Any:
    arguments: dict[str, Any] = {
        "state": MirrorState(INSTANCE, 5, 5),
        "rows": mirror_entries(5),
        "block": block_for(lines),
        "keyring": KEYRING,
        "accept_journal_loss": True,
    }
    arguments.update(overrides)
    return validate_journal_import_from_rows(
        arguments["state"], arguments["rows"], lines, arguments["block"], arguments["keyring"],
        destination, checkpoint_file, accept_journal_loss=arguments["accept_journal_loss"],
        acknowledged_records_lost=arguments.get("acknowledged_records_lost"),
    )


@pytest.mark.parametrize(
    ("forged", "tipo"),
    [("{" + f'"a": {"9" * 5000}' + "}", "ValueError"), ("[" * 200000, "RecursionError")],
    ids=["entero_gigante", "anidamiento"],
)
def test_una_exportacion_forjada_se_rechaza_como_JournalImportError_y_no_como_excepcion_cruda(
    destination: Path, checkpoint_file: Path, forged: str, tipo: str
) -> None:
    """Mide el ESLABON que yo habia verificado leyendo: que el rechazo nuevo del lector llega como el tipo que el
    CLI sabe convertir en codigo de salida 2 («rechazado, nada tocado») y no como excepcion cruda, que sale con 1
    («reintentar puede ayudar») para algo que no va a funcionar nunca.

    Las dos entradas no necesitan un sha valido: revientan antes de que se compruebe. Y `export_block` puede ser
    `{}` porque no se mira hasta `_require_block_matches`, varias lineas despues --no porque esta validacion sea la
    primera de todas: antes corre `require_destination_is_empty`, y el `match` anclado distingue su rechazo de este.

    El mensaje nombra SOLO el tipo de la excepcion. Esa decision la motiva un caso que NO esta parametrizado aqui
    --el sustituto solitario, cuyo texto original lleva el caracter del atacante, cubierto en la unitaria de
    `format.py`--; estos dos casos heredan la decision, no la demuestran.
    """
    with pytest.raises(JournalImportError, match=rf"^La exportacion no es valida \(linea 1: linea ilegible \({tipo}\)\)"):
        validate_journal_import_from_rows(
            MirrorState(INSTANCE, 5, 5), mirror_entries(5), [forged], {}, KEYRING, destination,
            checkpoint_file, accept_journal_loss=True,
        )


def _two_pseudonym_lines() -> list[str]:
    lines: list[str] = []
    previous = GENESIS_PREV
    for generation, pseudonym in ((1, None), (2, PSEUDONYM_A), (3, PSEUDONYM_B)):
        line, previous = build_line(
            instance_id=INSTANCE,  # type: ignore[arg-type]
            generation=generation,
            at=START + timedelta(minutes=generation),
            prev=previous,
            **entry_fields(generation, subject_byte=None if generation == 1 else 7, pseudonym=pseudonym),
        )
        lines.append(line)
    return lines


def test_journal_import_parses_each_line_once_itself_and_threads_the_fields_to_the_pseudonym_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dos sitios que parsean la misma linea pueden decidir distinto cuando uno de ellos parsea **desde un
    generador** (RecursionError por anidamiento del payload: un marco de generador cuesta 2 unidades del
    presupuesto del escaner de JSON, medido). La forma y los seudonimos tienen que decidir sobre UN solo parseo.

    **El nombre dice «itself» a proposito** (lo corrigio la revision): el `monkeypatch` es sobre el `parse_line` de
    `journal_import`, asi que NO ve el que hace `validate_chain`, que lo resuelve en su propio modulo. Cada linea se
    parsea en realidad DOS veces antes del MAC; lo que esto mide es que `journal_import` no la parsea mas de una, que
    es la ventana que se cerro. La segunda, la de `validate_chain`, esta cubierta por captura, no por construccion.
    """
    lines = _two_pseudonym_lines()
    calls: list[str] = []

    def counting_parse_line(line: str) -> dict[str, Any]:
        calls.append(line)
        return parse_line(line)

    monkeypatch.setattr(journal_import_module, "parse_line", counting_parse_line)

    last_generation, last_sha256, instance_id, parsed = _validate_export_shape(lines)

    assert (last_generation, instance_id) == (3, INSTANCE)
    assert [fields["generation"] for fields in parsed] == [1, 2, 3]
    assert last_sha256 == parsed[-1]["sha256"]
    with pytest.raises(JournalImportError, match="^La exportacion da dos seudonimos distintos para un mismo sujeto"):
        _reject_conflicting_pseudonyms(parsed)
    assert calls == lines


def test_rejections_keep_their_text_after_threading_the_parsed_fields(destination: Path) -> None:
    lines = journal_lines(4)
    with pytest.raises(JournalImportError, match="^La exportacion del diario esta vacia; no se importa nada\\.$"):
        run_import(destination, [], {})

    forged, _ = build_line(
        instance_id=INSTANCE,  # type: ignore[arg-type]
        generation=3,
        at=START,
        prev=json.loads(lines[1])["sha256"],
        **entry_fields(3, subject_byte=99),
    )
    with pytest.raises(
        JournalImportError,
        match=r"^La exportacion trae dos registros distintos para la generacion 3 \(linea 4\); no se importa nada\.$",
    ):
        run_import(destination, [*lines[:3], forged, lines[3]], block_for(lines))

    broken = [lines[0], lines[2], lines[3]]
    with pytest.raises(JournalImportError, match="^La cadena de la exportacion no es valida"):
        run_import(destination, broken, block_for(lines))

    pseudonym_lines = _two_pseudonym_lines()
    with pytest.raises(
        JournalImportError,
        match=r"^La exportacion da dos seudonimos distintos para un mismo sujeto \(generacion 3\); no se importa nada\.$",
    ):
        run_import(destination, pseudonym_lines, block_for(pseudonym_lines), rows=[], state=MirrorState(INSTANCE, 0, None))
    assert_nothing_written(destination)


def test_a_mirror_row_with_a_deeply_nested_payload_is_refused_cleanly_and_not_with_a_raw_recursion_error() -> None:
    """El cruce con el espejo tenia el mismo defecto de contrato, pero con OTRA entrada no confiable.

    `build_line_from_mirror_row` llega a `_reject_unsupported_types`, que recorre el payload con recursion de **Python**
    (limite ~1000, muy por debajo del borde del escaner de JSON). La entrada aqui no es la exportacion sino el
    **volcado restaurado**, que en una importacion es justo lo no confiable y **no exige clave**: su
    `RecursionError` salia crudo y el CLI terminaba con 1 («reintentar puede ayudar») en vez de 2.
    """
    payload: Any = {}
    for _ in range(2000):
        payload = {"n": payload}
    row = SimpleNamespace(generation=1, at=START + timedelta(minutes=1), **entry_fields(1))
    row.payload = payload

    with pytest.raises(JournalImportError, match=r"no produce una linea valida \(RecursionError\)"):
        _cross_check_against_mirror(MirrorState(INSTANCE, 1, 1), [row], journal_lines(1))


def _forged_nested_line(nesting: int) -> str | None:
    """Linea autocoherente con el payload anidado `nesting` niveles, o `None` si ni se puede construir.

    NO usa `build_line`: `_reject_unsupported_types` recorre el payload con recursion de Python, cuyo limite (~1000)
    esta muy por debajo del borde del escaner de JSON (~2997 medido), asi que `build_line` revienta antes de llegar
    a las profundidades que interesan. El forjado a mano es la unica forma de sembrar este caso.
    """
    payload: Any = {}
    for _ in range(nesting):
        payload = {"n": payload}
    try:
        return forged_line(
            1,
            instance_id=INSTANCE,
            subject_digest=b"",
            overrides={
                "kind": "journal_initialized",
                "subject_digest": None,
                "digest_key_version": None,
                "payload": payload,
            },
        )
    except RecursionError:
        return None


def test_no_payload_nesting_makes_the_validation_raise_anything_but_a_journal_import_error(
    destination: Path, checkpoint_file: Path
) -> None:
    """La ventana que existia cuando la forma y los seudonimos parseaban por separado.

    El eje correcto es el ANIDAMIENTO, y la primera version de esta prueba variaba la profundidad de pila del
    llamador, que no es. Medido al corregirla, y es lo que explica la ventana:

    - anidamiento maximo que `json.loads` acepta: **2997**;
    - el mismo consumido por un **generador**: **2995**. Un generador cuesta exactamente **2** unidades del
      presupuesto del escaner, que son las 2 de la ventana que se vio;
    - y la profundidad de pila extra **no cambia nada** (2997 a profundidad 1, 10, 100 y 300).

    O sea que lo que divergia no era «quien llama desde mas abajo» sino que `_reject_conflicting_pseudonyms`
    parseaba desde `parse_line(line) for line in lines`: el marco del generador gastaba las dos unidades que le
    faltaban. Por eso la prueba busca el borde sobre el anidamiento, a profundidad fija.

    En el borde y justo debajo, la validacion completa tiene que negarse con `JournalImportError` y **nunca** con una
    excepcion cruda. El `match` lo ancla: «El manifiesto declara» es un rechazo POSTERIOR, asi que solo se satisface
    si forma, pertenencia y seudonimos pasaron sin que nada se escapara.

    **Lo fragil, dicho porque la auditoria lo midio y yo no:** el borde al que converge la busqueda es el del
    **forjado**, no el del parseo --los dos valen 2995 aqui, asi que coinciden por casualidad feliz--. La banda
    divergente era 2993..2995, que es exactamente `range(low - 2, low + 1)`, y por eso esto SI pillo la regresion
    cuando la provoque. Pero si algo le cuesta un marco mas al forjado (otra vuelta en `canonical_json`, un nivel
    mas en `overrides`), `low` baja por debajo del borde del parseo y la ventana se va con el. Las dos puntas se
    afirman para que no pase en falso por arriba; esto otro queda dicho para quien lo toque.
    """

    def shape_passes(nesting: int) -> bool:
        line = _forged_nested_line(nesting)
        if line is None:
            return False
        try:
            _validate_export_shape([line])
        except JournalImportError:
            return False
        except RecursionError:
            # Alambre trampa, y HOY NO SE DISPARA: medido, el borde del forjado y el del parseo son el mismo (2995
            # los dos en esta maquina), asi que todos los `False` de la busqueda vienen de la rama «no se puede
            # forjar» y esta nunca se alcanza. Se queda porque no cuesta nada y avisaria si los dos bordes llegaran
            # a separarse, pero NO demuestra nada hoy: lo escribi como si lo demostrara y no era cierto (lo midio
            # la auditoria). Lo que de verdad vigila esta prueba es la banda de abajo.
            pytest.fail(f"un RecursionError se escapo de _validate_export_shape con anidamiento {nesting}")
        return True

    assert shape_passes(10), "un anidamiento de 10 debe pasar en cualquier build; si no, la siembra esta rota"
    low, high = 10, 100_000
    # Las DOS puntas se afirman, y la de arriba es la que importa: sin ella la biseccion la da por supuesta, y si en
    # algun build no hubiera borde por debajo de 100 000 convergeria a 99 999 y las tres aserciones de abajo pasarian
    # TRIVIALMENTE sin tocar la ventana. Es la misma vacuidad que esta pieza cierra en otros sitios, y la primera
    # version de esta prueba la cubria con un `skip` que la reescritura se llevo (hallazgo de la revision).
    assert not shape_passes(high), "no hay borde por debajo de 100 000: esta prueba no mediria nada"
    while low + 1 < high:
        middle = (low + high) // 2
        if shape_passes(middle):
            low = middle
        else:
            high = middle

    for nesting in range(low - 2, low + 1):
        line = _forged_nested_line(nesting)
        assert line is not None
        with pytest.raises(JournalImportError, match="^El manifiesto declara"):
            validate_journal_import_from_rows(
                MirrorState(INSTANCE, 0, None), [], [line], {}, KEYRING, destination, checkpoint_file,
                accept_journal_loss=True,
            )


def test_validate_only_returns_n_and_touches_nothing(destination: Path, checkpoint_file: Path) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    before = checkpoint_file.read_bytes()

    validation = validate_only(destination, checkpoint_file, lines)

    assert (validation.records_lost, validation.checkpoint_generation) == (4, 9)
    assert validation.checkpoint_state is CheckpointState.USABLE
    assert (validation.last_generation, validation.mirror_cross_checked_through, validation.lines_beyond_mirror) == (5, 5, 0)
    assert checkpoint_file.read_bytes() == before
    assert not destination.exists() and not destination.parent.exists()
    assert superseded_files(checkpoint_file) == []


def test_validate_only_and_the_write_path_agree_on_n(destination: Path, checkpoint_file: Path) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)

    measured = validate_only(destination, checkpoint_file, lines).records_lost
    written = run_import(
        destination, lines, block_for(lines), checkpoint_file=checkpoint_file,
        accept_journal_loss=True, acknowledged_records_lost=measured,
    )

    assert measured == written.records_lost == 4


def test_validate_only_without_a_checkpoint_ahead_measures_zero(destination: Path, checkpoint_file: Path) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=3, sha256=json.loads(lines[2])["sha256"])

    assert validate_only(destination, checkpoint_file, lines).records_lost == 0


def tampered_mac(lines: list[str]) -> dict[str, Any]:
    return {**block_for(lines), "mac": "0" * 64}


@pytest.mark.parametrize(
    ("planted", "overrides", "message"),
    [
        ("none", {"state": MirrorState(OTHER_INSTANCE, 5, 5)}, "otra instancia"),
        ("none", {"block": "mac"}, "MAC de la exportacion no cuadra"),
        ("replaced", {}, "contradice la exportacion"),
        ("none", {"rows": "diverged"}, "no coincide con su fila del espejo"),
        ("ahead", {"accept_journal_loss": False}, "faltan al menos 4 registros"),
        ("ahead", {"acknowledged_records_lost": 3}, "no es el que mide la importacion"),
    ],
    ids=["other_instance", "mac", "tail_replaced_with_flag", "mirror_cross_check", "ahead_without_flag", "bad_ack"],
)
def test_validate_only_rejects_exactly_where_the_write_path_does(
    destination: Path, checkpoint_file: Path, planted: str, overrides: dict[str, Any], message: str
) -> None:
    lines = journal_lines(5)
    if planted == "replaced":
        plant_checkpoint(checkpoint_file, generation=3, sha256="b" * 64)
    elif planted == "ahead":
        plant_checkpoint(checkpoint_file, generation=9)
    if overrides.get("block") == "mac":
        overrides = {**overrides, "block": tampered_mac(lines)}
    if overrides.get("rows") == "diverged":
        rows = mirror_entries(5)
        rows[3].payload = {"n": 4000}
        overrides = {**overrides, "rows": rows}

    with pytest.raises(JournalImportError, match=message):
        validate_only(destination, checkpoint_file, lines, **overrides)
    write_overrides = {
        "state": overrides.get("state"),
        "rows": overrides.get("rows"),
        "block": overrides.get("block", block_for(lines)),
        "accept_journal_loss": overrides.get("accept_journal_loss", True),
        "acknowledged_records_lost": overrides.get("acknowledged_records_lost"),
    }
    with pytest.raises(JournalImportError, match=message):
        run_import(
            destination, lines, write_overrides["block"], state=write_overrides["state"],
            rows=write_overrides["rows"], checkpoint_file=checkpoint_file,
            accept_journal_loss=write_overrides["accept_journal_loss"],
            acknowledged_records_lost=write_overrides["acknowledged_records_lost"],
        )
    assert not destination.exists()


def test_a_failed_restore_raises_its_own_subclass_so_the_console_can_tell_it_touched_something(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.write_new_journal", raising(OSError("disco lleno")))
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.restore_superseded_checkpoint", raising(PermissionError("x")))

    with pytest.raises(JournalImportRestoreFailed):
        accept_loss_import(destination, checkpoint_file, lines)

    # Un rechazo normal NO es la subclase: ahi no se toco nada.
    with pytest.raises(JournalImportError) as plain:
        run_import(destination, lines, tampered_mac(lines))
    assert not isinstance(plain.value, JournalImportRestoreFailed)


def test_a_set_aside_left_by_a_killed_import_fails_closed_names_the_file_and_writes_nothing(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    # El estado que deja un SIGKILL entre apartar y escribir: apartado presente, punto de control ausente, sin diario.
    leftover = set_aside_superseded_checkpoint(checkpoint_file, 9)

    with pytest.raises(JournalImportError) as refused:
        run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    message = str(refused.value)
    assert leftover.name in message and "FUERA" in message
    assert "borre" not in message.lower(), "no se le dice que lo borre; solo 'sin borrarlo'"
    assert_nothing_written(destination)
    assert leftover.exists() and not checkpoint_file.exists()
    # `match` atado a la frase entera, no a la palabra «FUERA» sola: hoy este es el unico MENSAJE de `src` que la
    # contiene (la palabra sale ademas en un comentario y en un docstring, que no son mensajes), pero un mensaje
    # futuro que la contenga dejaria de distinguirse y nadie se enteraria.
    with pytest.raises(JournalImportError, match="muevalo FUERA de ese directorio"):
        validate_journal_import_from_rows(
            MirrorState(INSTANCE, 5, 5), mirror_entries(5), lines, block_for(lines), KEYRING, destination,
            checkpoint_file, accept_journal_loss=True, acknowledged_records_lost=4,
        )


def test_a_set_aside_next_to_a_usable_checkpoint_is_the_benign_completed_case_and_imports(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    leftover = set_aside_superseded_checkpoint(checkpoint_file, 9)
    # Lo que deja una importacion completada: el apartado conservado y el punto de control resembrado y usable.
    plant_checkpoint(checkpoint_file, generation=5, sha256=json.loads(lines[-1])["sha256"])

    result = run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    assert destination.read_text(encoding="utf-8") == "\n".join(lines) + "\n"
    assert result.checkpoint_state is CheckpointState.USABLE and leftover.exists()


def test_the_way_out_the_message_offers_works(destination: Path, checkpoint_file: Path, tmp_path: Path) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    leftover = set_aside_superseded_checkpoint(checkpoint_file, 9)
    with pytest.raises(JournalImportError, match="muevalo FUERA de ese directorio"):
        run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    leftover.replace(tmp_path / "elsewhere.json")

    result = run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)
    assert result.checkpoint_state is CheckpointState.ABSENT and result.records_lost == 0


def test_a_clean_checkpoint_directory_and_other_files_do_not_trip_the_set_aside_check(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=5, sha256=json.loads(lines[-1])["sha256"])
    (checkpoint_file.parent / f"{checkpoint_file.name}.rejected-20261126T000000000000Z-abcd").write_text("x")

    result = run_import(destination, lines, block_for(lines), checkpoint_file=checkpoint_file)

    assert result.checkpoint_state is CheckpointState.USABLE and not result.checkpoint_set_aside


def test_a_reseed_that_neither_wrote_nor_raised_is_reported_and_leaves_the_journal_whole(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    # Simula los tres retornos silenciosos de `write_checkpoint`: no escribe y no lanza.
    monkeypatch.setattr(f"{JOURNAL_IMPORT_MODULE}.write_checkpoint", lambda *args, **kwargs: None)

    result = accept_loss_import(destination, checkpoint_file, lines)

    assert result.checkpoint_reseeded is False
    # Sub-caso BENIGNO: no quedo nada en disco, asi que no hay contradiccion que niegue el arranque.
    assert result.checkpoint_left_contradicting is False
    assert destination.read_text(encoding="utf-8") == "\n".join(lines) + "\n"
    assert read_checkpoint(checkpoint_file, KEYRING, INSTANCE).state is CheckpointState.ABSENT


def test_a_reseed_that_leaves_a_contradicting_usable_checkpoint_is_flagged_and_the_startup_denies(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    monkeypatch.setattr(
        f"{JOURNAL_IMPORT_MODULE}.write_checkpoint",
        lambda path, *args, **kwargs: plant_checkpoint(path, 5, "f" * 64),
    )

    result = accept_loss_import(destination, checkpoint_file, lines)

    assert (result.checkpoint_reseeded, result.checkpoint_left_contradicting) == (False, True)
    with pytest.raises(JournalStartupRefused, match="se reescribio"):
        verify_checkpoint_against_tail(
            MirrorState(INSTANCE, 5, 5),
            read_checkpoint(checkpoint_file, KEYRING, INSTANCE),
            read_journal_tail(destination),
            destination,
            checkpoint_file,
        )


def test_a_usable_checkpoint_legitimately_behind_with_the_right_sha_is_benign(
    destination: Path, checkpoint_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)
    monkeypatch.setattr(
        f"{JOURNAL_IMPORT_MODULE}.write_checkpoint",
        lambda path, *args, **kwargs: plant_checkpoint(path, 3, json.loads(lines[2])["sha256"]),
    )

    result = accept_loss_import(destination, checkpoint_file, lines)

    assert (result.checkpoint_reseeded, result.checkpoint_left_contradicting) == (False, False)


def test_the_import_result_rejects_a_contradicting_checkpoint_that_was_reseeded() -> None:
    with pytest.raises(ValueError, match="contradictorio y resembrado"):
        JournalImportResult(
            5, 5, 5, 0, True, False, CheckpointState.USABLE, 9, checkpoint_set_aside=True, records_lost=4,
            checkpoint_reseeded=True, checkpoint_left_contradicting=True,
        )


IMPORT_MODULE = "melora.platform.security_journal.journal_import"


async def _import_with_engine(
    destination: Path,
    monkeypatch: pytest.MonkeyPatch,
    engine: RecordingEngine,
    lines: list[str],
    block: dict[str, Any] | None = None,
    mirror_count: int = 5,
) -> JournalImportResult:
    async def read_fake(_engine: Any, _export_file: Path, _journal_file: Path) -> Any:
        return lines, MirrorState(INSTANCE, mirror_count, mirror_count), mirror_entries(mirror_count)

    monkeypatch.setattr(f"{IMPORT_MODULE}._read_export_and_mirror", read_fake)
    return await import_journal_export(
        engine,  # type: ignore[arg-type]
        destination.parent / "export.jsonl",
        block if block is not None else block_for(lines),
        KEYRING,
        destination,
        destination.parent.parent / "keyring" / "absent.json",
        accept_journal_loss=False,
        acknowledged_records_lost=None,
    )


async def test_import_leaves_the_state_pending_before_writing_the_journal(
    destination: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    real_write = import_journal_from_rows.__globals__["write_new_journal"]

    def recording_write(journal_file: Path, lines: list[str]) -> None:
        events.append("write")
        real_write(journal_file, lines)

    monkeypatch.setattr(f"{IMPORT_MODULE}.write_new_journal", recording_write)
    engine = RecordingEngine(events)

    # La cola es EXACTAMENTE la del espejo: el caso sin ninguna otra senal.
    await _import_with_engine(destination, monkeypatch, engine, journal_lines(5))

    assert events == ["update", "write"] and engine.state == "pending"


async def test_import_with_a_failing_pending_update_writes_no_journal(
    destination: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = RecordingEngine([], fail_with=ConnectionRefusedError("sin base"))

    with pytest.raises(ConnectionRefusedError):
        await _import_with_engine(destination, monkeypatch, engine, journal_lines(5))

    assert_nothing_written(destination)


async def test_import_with_a_missing_state_row_raises_and_writes_no_journal(
    destination: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(RestoreStateNotLeftPending):
        await _import_with_engine(destination, monkeypatch, RecordingEngine([], state=None), journal_lines(5))

    assert_nothing_written(destination)


async def test_a_rejected_import_does_not_leave_the_state_pending(
    destination: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    good_block = block_for(journal_lines(5))
    shorter = journal_lines(4)  # el bloque del manifiesto no describe esta exportacion: se rechaza antes de marcar

    with pytest.raises(JournalImportError, match="El manifiesto declara"):
        await _import_with_engine(destination, monkeypatch, RecordingEngine(events), shorter, good_block)

    assert events == []
    assert_nothing_written(destination)


def _import_core(destination: Path, lines: list[str], **witness: Any) -> JournalImportResult:
    return import_journal_from_rows(
        MirrorState(INSTANCE, 5, 5),
        mirror_entries(5),
        lines,
        block_for(lines),
        KEYRING,
        destination,
        destination.parent.parent / "keyring" / "absent.json",
        accept_journal_loss=False,
        acknowledged_records_lost=None,
        **witness,
    )


def test_the_core_refuses_to_write_without_the_gate_witness(destination: Path) -> None:
    with pytest.raises(TypeError, match="restore_gate_closed"):
        _import_core(destination, journal_lines(5))

    assert_nothing_written(destination)


@pytest.mark.parametrize("forged", [True, None, "closed", object()], ids=["true", "none", "string", "object"])
def test_the_core_refuses_a_forged_witness_and_writes_nothing(destination: Path, forged: Any) -> None:
    with pytest.raises(JournalImportError, match="compuerta"):
        _import_core(destination, journal_lines(5), restore_gate_closed=forged)

    assert_nothing_written(destination)


def test_the_witness_cannot_be_built_by_hand_or_subclassed() -> None:
    with pytest.raises(TypeError):
        RestoreGateClosedWitness(True)
    with pytest.raises(TypeError):
        type("Forged", (RestoreGateClosedWitness,), {})


def test_the_core_writes_with_the_witness_the_gate_closer_produces(destination: Path) -> None:
    result = _import_core(destination, journal_lines(5), restore_gate_closed=closed_gate())

    assert result.lines_imported == 5 and destination.exists()


def test_a_good_reseed_is_confirmed_by_rereading_a_checkpoint_that_attests_the_tail(
    destination: Path, checkpoint_file: Path
) -> None:
    lines = journal_lines(5)
    plant_checkpoint(checkpoint_file, generation=9)

    result = accept_loss_import(destination, checkpoint_file, lines)

    reread = read_checkpoint(checkpoint_file, KEYRING, INSTANCE)
    assert result.checkpoint_reseeded is True
    assert (reread.state, reread.generation, reread.sha256) == (
        CheckpointState.USABLE, 5, json.loads(lines[-1])["sha256"]
    )


class _EngineThatMarksTheDatabaseWasReached:
    def connect(self) -> Any:
        raise ConnectionAbortedError("la lectura del fichero ya paso")


async def _read_export(export_file: Path, destination: Path) -> Any:
    return await _read_export_and_mirror(
        _EngineThatMarksTheDatabaseWasReached(),  # type: ignore[arg-type]
        export_file,
        destination,
    )


async def test_an_export_over_the_cap_is_rejected_before_it_is_decoded(
    tmp_path: Path, destination: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export_file = tmp_path / "export.jsonl"
    export_file.write_bytes(b"x" * 11)
    monkeypatch.setattr(f"{IMPORT_MODULE}.JOURNAL_EXPORT_MAX_BYTES", 10)

    with pytest.raises(JournalImportError, match="supera el tamano maximo"):
        await _read_export(export_file, destination)


async def test_an_export_that_is_a_directory_is_rejected_without_reading_it(
    tmp_path: Path, destination: Path
) -> None:
    export_file = tmp_path / "export.jsonl"
    export_file.mkdir()

    with pytest.raises(JournalImportError, match=r"No se pudo leer la exportacion del diario \(NotARegularFileError\)"):
        await _read_export(export_file, destination)


async def test_an_export_that_vanished_is_rejected_with_its_own_message(
    tmp_path: Path, destination: Path
) -> None:
    with pytest.raises(JournalImportError, match="desaparecio antes de leerla"):
        await _read_export(tmp_path / "export.jsonl", destination)


async def test_an_export_within_the_cap_is_read_and_reaches_the_database(
    tmp_path: Path, destination: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export_file = tmp_path / "export.jsonl"
    export_file.write_bytes(b"x" * 10)
    monkeypatch.setattr(f"{IMPORT_MODULE}.JOURNAL_EXPORT_MAX_BYTES", 10)

    with pytest.raises(ConnectionAbortedError):
        await _read_export(export_file, destination)
