"""Importacion de una exportacion del diario (M25 P9 S5a, ADR-0044 decision 7). Nucleo sincrono, sin base."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from melora.platform.keyring import Keyring
from melora.platform.security_journal.checkpoint import CheckpointState, checkpoint_mac, write_checkpoint
from melora.platform.security_journal.format import GENESIS_PREV, build_line, parse_line, validate_chain
from melora.platform.security_journal.reconcile import (
    append_overridden_to_journal,
    effective_user_deleted,
    read_effective_records,
)
from melora.platform.security_journal.journal_import import (
    FRESHNESS_LIMIT,
    JournalImportError,
    JournalImportResult,
    import_journal_from_rows,
)
from melora.platform.security_journal.startup import MirrorState
from melora.platform.security_journal.writer import JournalWrittenButNotClosed, _ExclusiveFileLock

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
    )


def plant_checkpoint(path: Path, generation: int, sha256: str = "a" * 64) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_checkpoint(
        path, KEYRING, generation, sha256, INSTANCE, sha256_at_generation=lambda _generation: None, contrasted_after=0
    )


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
    assert "faltan 4 registros" in message
    assert "no es la mas reciente" in message
    assert "--accept-journal-loss" in message and "AUN NO" not in message and "NO salta esta comprobacion" in message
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


def test_failure_messages_carry_no_digests_or_pseudonyms(destination: Path) -> None:
    lines = journal_lines(5)
    rows = mirror_entries(5)
    rows[3].payload = {"n": 4000}

    with pytest.raises(JournalImportError) as raised:
        run_import(destination, lines, block_for(lines), rows=rows)
    message = str(raised.value)
    assert (bytes([4]) * 32).hex() not in message
    assert "deleted-user" not in message
