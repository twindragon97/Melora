"""Reconstruccion del diario desde el espejo (M25 P9 S3, ADR-0004 §8.7). Nucleo sincrono, sin base."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from melora.platform.keyring import Keyring
from melora.platform.security_journal import writer as writer_module
from melora.platform.security_journal.checkpoint import (
    CheckpointState,
    CheckpointVerdict,
    incomplete_set_aside_refusal,
    read_checkpoint,
    set_aside_superseded_checkpoint,
    superseded_checkpoint_names,
    write_checkpoint,
)
from melora.platform.security_journal.format import GENESIS_PREV, build_line, validate_chain
from melora.platform.security_journal.rebuild import (
    JournalCheckpointMismatch,
    JournalRebuildError,
    JournalRebuildResult,
    JournalRebuildValidation,
    rebuild_journal_from_mirror,
    rebuild_journal_from_rows,
    validate_journal_rebuild_from_rows,
)
from melora.platform.security_journal.reconcile import JournalReconciliationError
from melora.platform.security_journal.restore_pending import (
    RestoreGateClosedWitness,
    RestoreStateNotLeftPending,
    close_restore_gate,
    leave_restore_pending,
)
from melora.platform.security_journal.startup import MirrorState, verify_checkpoint_against_tail
from melora.platform.security_journal.writer import (
    JournalWrittenButNotClosed,
    _ExclusiveFileLock,
    read_journal_tail,
)

REBUILD_MODULE = "melora.platform.security_journal.rebuild"

INSTANCE = "0b1f4c52-7d0e-4c3a-9a55-3f6a1d2e8b90"
KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
START = datetime(2026, 11, 20, 10, 0, 0, tzinfo=timezone.utc)


def _entry_fields(generation: int) -> dict[str, Any]:
    if generation == 1:
        return {"kind": "journal_initialized", "subject_digest": None, "digest_key_version": None, "payload": {}}
    return {
        "kind": "user_disabled" if generation % 2 else "user_deleted",
        "subject_digest": bytes([generation]) * 32,
        "digest_key_version": 1,
        "payload": {"reason": f"motivo-{generation}", "nested": {"n": generation}},
    }


def _mirror_entries(count: int) -> list[SimpleNamespace]:
    return [
        SimpleNamespace(generation=generation, at=START + timedelta(minutes=generation), **_entry_fields(generation))
        for generation in range(1, count + 1)
    ]


def _original_lines(count: int) -> list[str]:
    """El diario tal como lo habria escrito el vaciado, construido sin pasar por el codigo bajo prueba."""
    lines: list[str] = []
    previous = GENESIS_PREV
    for generation in range(1, count + 1):
        line, previous = build_line(
            instance_id=INSTANCE,  # type: ignore[arg-type]
            generation=generation,
            at=START + timedelta(minutes=generation),
            prev=previous,
            **_entry_fields(generation),
        )
        lines.append(line)
    return lines


def _mirror_state(count: int) -> MirrorState:
    return MirrorState(INSTANCE, count, count)


def _sha_of(lines: list[str], generation: int) -> str:
    import json

    return json.loads(lines[generation - 1])["sha256"]


def _sign_checkpoint(checkpoint_file: Path, lines: list[str], generation: int, sha256: str | None = None) -> None:
    write_checkpoint(
        checkpoint_file,
        KEYRING,
        generation,
        sha256 if sha256 is not None else _sha_of(lines, generation),
        INSTANCE,
        sha256_at_generation=lambda _generation: None,
        contrasted_after=0,
    )


def _rebuild(tmp_path: Path, count: int = 5, state: MirrorState | None = None) -> JournalRebuildResult:
    return rebuild_journal_from_rows(
        state or _mirror_state(count),
        _mirror_entries(count),
        tmp_path / "instance" / "journal.jsonl",
        KEYRING,
        tmp_path / "keyring" / "journal.checkpoint",
    )


def test_rebuilds_a_multi_line_mirror_with_a_valid_chain(tmp_path: Path) -> None:
    result = _rebuild(tmp_path, 6)

    written = (tmp_path / "instance" / "journal.jsonl").read_text(encoding="utf-8")
    assert written.endswith("\n")
    lines = written.splitlines()
    assert len(lines) == 6
    assert validate_chain(lines)[0] == 6
    assert (result.lines_rebuilt, result.last_generation) == (6, 6)


def test_rebuilt_journal_is_byte_identical_to_the_lost_one(tmp_path: Path) -> None:
    journal_file = tmp_path / "instance" / "journal.jsonl"
    original = ("\n".join(_original_lines(7)) + "\n").encode("utf-8")
    journal_file.parent.mkdir()
    journal_file.write_bytes(original)
    journal_file.unlink()  # se pierde el volumen

    _rebuild(tmp_path, 7)

    assert journal_file.read_bytes() == original


def test_checkpoint_that_matches_is_verified(tmp_path: Path) -> None:
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    lines = _original_lines(5)
    _sign_checkpoint(checkpoint_file, lines, 3)  # por detras de la cola: es legitimo

    result = _rebuild(tmp_path, 5)

    assert result.checkpoint_verified is True
    assert result.checkpoint_state is CheckpointState.USABLE
    assert result.checkpoint_generation == 3  # lo que avala el punto de control, no la ultima (5)
    assert (tmp_path / "instance" / "journal.jsonl").exists()


def test_checkpoint_at_the_tail_attests_the_last_generation(tmp_path: Path) -> None:
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    _sign_checkpoint(checkpoint_file, _original_lines(5), 5)

    result = _rebuild(tmp_path, 5)

    assert result.checkpoint_generation == result.last_generation == 5


def test_checkpoint_that_does_not_match_fails_closed_and_writes_nothing(tmp_path: Path) -> None:
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    _sign_checkpoint(checkpoint_file, _original_lines(5), 3, sha256="f" * 64)
    checkpoint_before = checkpoint_file.read_bytes()

    with pytest.raises(JournalCheckpointMismatch, match="tail_replaced"):
        _rebuild(tmp_path, 5)

    assert not (tmp_path / "instance" / "journal.jsonl").exists()
    assert checkpoint_file.read_bytes() == checkpoint_before


def test_checkpoint_ahead_of_the_mirror_fails_closed(tmp_path: Path) -> None:
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    _sign_checkpoint(checkpoint_file, _original_lines(8), 8)

    with pytest.raises(JournalCheckpointMismatch, match="tail_truncated"):
        _rebuild(tmp_path, 5)

    assert not (tmp_path / "instance" / "journal.jsonl").exists()


def test_without_checkpoint_it_rebuilds_and_says_it_could_not_verify(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR):
        result = _rebuild(tmp_path, 4)

    assert result.checkpoint_verified is False
    assert result.checkpoint_state is CheckpointState.ABSENT
    assert result.checkpoint_generation is None
    assert result.lines_rebuilt == 4
    assert "rebuild_checkpoint_not_verified" in caplog.text
    assert "0404040404" not in caplog.text  # ni digests ni seudonimos en el registro


def test_unverifiable_checkpoint_does_not_block_and_is_reported(tmp_path: Path) -> None:
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    checkpoint_file.write_text("no es un punto de control", encoding="utf-8")

    result = _rebuild(tmp_path, 3)

    assert (result.checkpoint_verified, result.checkpoint_state) == (False, CheckpointState.UNVERIFIABLE)
    assert result.checkpoint_generation is None
    assert checkpoint_file.read_text(encoding="utf-8") == "no es un punto de control"


def test_existing_non_empty_journal_fails_closed_and_is_untouched(tmp_path: Path) -> None:
    journal_file = tmp_path / "instance" / "journal.jsonl"
    journal_file.parent.mkdir()
    journal_file.write_bytes(b"vivo\n")

    with pytest.raises(JournalRebuildError, match="no esta vacio"):
        _rebuild(tmp_path, 3)

    assert journal_file.read_bytes() == b"vivo\n"


def test_existing_empty_journal_is_filled(tmp_path: Path) -> None:
    journal_file = tmp_path / "instance" / "journal.jsonl"
    journal_file.parent.mkdir()
    journal_file.write_bytes(b"")

    result = _rebuild(tmp_path, 3)

    assert result.lines_rebuilt == 3
    assert len(journal_file.read_text(encoding="utf-8").splitlines()) == 3


def test_empty_mirror_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(JournalRebuildError, match="ninguna entrada"):
        rebuild_journal_from_rows(
            MirrorState(INSTANCE, 0, None),
            [],
            tmp_path / "instance" / "journal.jsonl",
            KEYRING,
            tmp_path / "keyring" / "journal.checkpoint",
        )

    assert not (tmp_path / "instance").exists()


def test_mirror_with_a_gap_fails_closed_and_writes_nothing(tmp_path: Path) -> None:
    entries = _mirror_entries(5)
    del entries[2]

    with pytest.raises(JournalRebuildError, match="cadena"):
        rebuild_journal_from_rows(
            _mirror_state(5),
            entries,
            tmp_path / "instance" / "journal.jsonl",
            KEYRING,
            tmp_path / "keyring" / "journal.checkpoint",
        )

    assert not (tmp_path / "instance" / "journal.jsonl").exists()


def test_mirror_that_claims_more_appended_lines_than_it_has_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(JournalRebuildError, match="no se escribe nada"):
        _rebuild(tmp_path, 4, state=MirrorState(INSTANCE, 6, 6))

    assert not (tmp_path / "instance" / "journal.jsonl").exists()


def test_failed_write_leaves_no_journal_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_write(descriptor: int, data: bytes) -> None:
        os.write(descriptor, data[:10])
        raise OSError("disco lleno")

    monkeypatch.setattr(writer_module, "_write_fully", failing_write)

    with pytest.raises(OSError, match="disco lleno"):
        _rebuild(tmp_path, 4)

    assert not (tmp_path / "instance" / "journal.jsonl").exists()


def test_failed_write_on_a_preexisting_empty_file_truncates_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_file = tmp_path / "instance" / "journal.jsonl"
    journal_file.parent.mkdir()
    journal_file.write_bytes(b"")

    def failing_write(descriptor: int, data: bytes) -> None:
        os.write(descriptor, data[:10])
        raise OSError("disco lleno")

    monkeypatch.setattr(writer_module, "_write_fully", failing_write)

    with pytest.raises(OSError, match="disco lleno"):
        _rebuild(tmp_path, 4)

    assert journal_file.read_bytes() == b""


# --- La otra mitad de D-403: la base SI se restauro y el punto de control sobrevivio por delante ---


def _restored_rebuild(tmp_path: Path, count: int = 5, *, declared: bool = True) -> JournalRebuildResult:
    return rebuild_journal_from_rows(
        _mirror_state(count),
        _mirror_entries(count),
        tmp_path / "instance" / "journal.jsonl",
        KEYRING,
        tmp_path / "keyring" / "journal.checkpoint",
        database_was_restored=declared,
        restore_gate_closed=_closed_gate() if declared else None,
    )


def _plant_ahead_checkpoint(tmp_path: Path, generation: int = 9) -> Path:
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    write_checkpoint(
        checkpoint_file, KEYRING, generation, "c" * 64, INSTANCE,
        sha256_at_generation=lambda _generation: None, contrasted_after=0,
    )
    return checkpoint_file


def _superseded(checkpoint_file: Path) -> list[Path]:
    return sorted(checkpoint_file.parent.glob(f"{checkpoint_file.name}.superseded-g*"))


def _assert_startup_does_not_deny(tmp_path: Path, checkpoint_file: Path, count: int = 5) -> None:
    """El comprobador REAL del arranque, con el punto de control y la cola releidos del disco."""
    journal_file = tmp_path / "instance" / "journal.jsonl"
    reading = read_checkpoint(checkpoint_file, KEYRING, INSTANCE)
    verify_checkpoint_against_tail(
        MirrorState(INSTANCE, count, count), reading, read_journal_tail(journal_file), journal_file, checkpoint_file
    )


def test_a_checkpoint_ahead_without_the_declaration_still_rejects_and_touches_nothing(tmp_path: Path) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)
    before = checkpoint_file.read_bytes()

    with pytest.raises(JournalCheckpointMismatch, match="tail_truncated"):
        _restored_rebuild(tmp_path, declared=False)

    assert not (tmp_path / "instance" / "journal.jsonl").exists()
    assert checkpoint_file.read_bytes() == before and _superseded(checkpoint_file) == []


def test_the_declaration_is_not_permissive_by_default(tmp_path: Path) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)

    with pytest.raises(JournalCheckpointMismatch):
        rebuild_journal_from_rows(
            _mirror_state(5), _mirror_entries(5), tmp_path / "instance" / "journal.jsonl", KEYRING, checkpoint_file
        )


def test_with_the_declaration_it_writes_sets_aside_reseeds_and_the_startup_check_does_not_deny(tmp_path: Path) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path, generation=9)

    result = _restored_rebuild(tmp_path)

    lines = _original_lines(5)
    journal_file = tmp_path / "instance" / "journal.jsonl"
    assert journal_file.read_text(encoding="utf-8") == "\n".join(lines) + "\n"
    assert (result.records_lost, result.checkpoint_set_aside, result.checkpoint_generation) == (4, True, 9)
    assert result.checkpoint_reseeded is True
    [kept] = _superseded(checkpoint_file)
    assert "superseded-g9-" in kept.name
    assert read_checkpoint(kept, KEYRING, INSTANCE).generation == 9
    reseeded = read_checkpoint(checkpoint_file, KEYRING, INSTANCE)
    assert (reseeded.state, reseeded.generation, reseeded.sha256) == (
        CheckpointState.USABLE, 5, _sha_of(lines, 5)
    )
    _assert_startup_does_not_deny(tmp_path, checkpoint_file)


def test_the_declaration_with_a_matching_or_absent_checkpoint_loses_nothing(tmp_path: Path) -> None:
    result = _restored_rebuild(tmp_path, 4)

    assert (result.records_lost, result.checkpoint_set_aside, result.checkpoint_reseeded) == (0, False, True)


@pytest.mark.parametrize("verdict", [CheckpointVerdict.TAIL_REPLACED, CheckpointVerdict.LINE_MISSING])
def test_the_declaration_does_not_cover_a_contradiction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verdict: CheckpointVerdict
) -> None:
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    _sign_checkpoint(checkpoint_file, _original_lines(5), 3, sha256="f" * 64)
    before = checkpoint_file.read_bytes()
    monkeypatch.setattr(f"{REBUILD_MODULE}.classify_checkpoint", lambda **_kwargs: verdict)

    with pytest.raises(JournalCheckpointMismatch, match=verdict.value):
        _restored_rebuild(tmp_path)

    assert not (tmp_path / "instance" / "journal.jsonl").exists()
    assert checkpoint_file.read_bytes() == before and _superseded(checkpoint_file) == []


def test_a_real_tail_replaced_with_the_declaration_still_rejects(tmp_path: Path) -> None:
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    _sign_checkpoint(checkpoint_file, _original_lines(5), 3, sha256="f" * 64)

    with pytest.raises(JournalCheckpointMismatch, match="tail_replaced"):
        _restored_rebuild(tmp_path)

    assert _superseded(checkpoint_file) == []


@pytest.mark.parametrize(
    "failure", [OSError("disco lleno antes del fsync"), KeyboardInterrupt()], ids=["oserror", "raw-interrupt"]
)
def test_a_journal_that_was_not_written_gives_the_checkpoint_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)
    original = checkpoint_file.read_bytes()

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise failure

    monkeypatch.setattr(f"{REBUILD_MODULE}.write_new_journal", fail)

    with pytest.raises(type(failure)):
        _restored_rebuild(tmp_path)

    assert checkpoint_file.read_bytes() == original and _superseded(checkpoint_file) == []
    assert not (tmp_path / "instance" / "journal.jsonl").exists()


def test_a_written_but_not_closed_journal_keeps_the_checkpoint_aside_and_the_startup_check_does_not_deny(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_release = _ExclusiveFileLock.release

    def release_then_fail(self: _ExclusiveFileLock) -> None:
        original_release(self)
        raise OSError("fallo al soltar el cerrojo")

    monkeypatch.setattr(_ExclusiveFileLock, "release", release_then_fail)
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)

    with pytest.raises(JournalWrittenButNotClosed):
        _restored_rebuild(tmp_path)

    monkeypatch.setattr(_ExclusiveFileLock, "release", original_release)
    assert len(_superseded(checkpoint_file)) == 1
    assert read_checkpoint(checkpoint_file, KEYRING, INSTANCE).state is CheckpointState.ABSENT
    _assert_startup_does_not_deny(tmp_path, checkpoint_file)


def test_a_failed_reseed_is_reported_and_leaves_an_absent_checkpoint_the_startup_tolerates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)

    def failing_reseed(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("volumen de solo lectura")

    monkeypatch.setattr(f"{REBUILD_MODULE}.write_checkpoint", failing_reseed)

    result = _restored_rebuild(tmp_path)

    assert (result.checkpoint_set_aside, result.checkpoint_reseeded) == (True, False)
    _assert_startup_does_not_deny(tmp_path, checkpoint_file)


@pytest.mark.parametrize(
    "fields",
    [
        {"records_lost": 2},  # perdida sin apartado
        {"checkpoint_set_aside": True},  # apartado sin perdida
        {"checkpoint_reseeded": False},  # resiembra fallida sin apartado
        {"records_lost": -1},
        {"records_lost": 2, "checkpoint_set_aside": True},  # el punto de control no esta a esa distancia
        {"checkpoint_generation": 9},  # por delante sin apartar (y estado no USABLE)
    ],
)
def test_the_result_rejects_incoherent_states(fields: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="incoherente"):
        JournalRebuildResult(5, 5, CheckpointState.ABSENT, **fields)


def test_the_result_rejects_a_checkpoint_ahead_that_was_not_set_aside() -> None:
    with pytest.raises(ValueError, match="incoherente"):
        JournalRebuildResult(5, 5, CheckpointState.USABLE, 9)


# --- La entrada de SOLO VALIDAR: ensena N sin tocar nada, y es el unico sitio que decide ---


def _validate(tmp_path: Path, count: int = 5, *, declared: bool = True) -> JournalRebuildValidation:
    return validate_journal_rebuild_from_rows(
        _mirror_state(count),
        _mirror_entries(count),
        tmp_path / "instance" / "journal.jsonl",
        KEYRING,
        tmp_path / "keyring" / "journal.checkpoint",
        database_was_restored=declared,
    )


def _closed_gate() -> RestoreGateClosedWitness:
    """El testigo por la unica via legitima: cerrando la compuerta contra un motor falso."""
    return asyncio.run(close_restore_gate(_RecordingEngine([])))  # type: ignore[arg-type]


@pytest.mark.parametrize("forged", [None, True, "closed", object()], ids=["none", "true", "string", "object"])
def test_the_core_refuses_the_declaration_without_a_real_gate_witness_and_writes_nothing(
    tmp_path: Path, forged: Any
) -> None:
    with pytest.raises(JournalRebuildError, match="compuerta"):
        rebuild_journal_from_rows(
            _mirror_state(5),
            _mirror_entries(5),
            tmp_path / "instance" / "journal.jsonl",
            KEYRING,
            tmp_path / "keyring" / "journal.checkpoint",
            database_was_restored=True,
            restore_gate_closed=forged,
        )

    assert not (tmp_path / "instance").exists()


def test_the_core_refuses_the_declaration_when_the_witness_is_left_out(tmp_path: Path) -> None:
    with pytest.raises(JournalRebuildError, match="compuerta"):
        rebuild_journal_from_rows(
            _mirror_state(5),
            _mirror_entries(5),
            tmp_path / "instance" / "journal.jsonl",
            KEYRING,
            tmp_path / "keyring" / "journal.checkpoint",
            database_was_restored=True,
        )

    assert not (tmp_path / "instance" / "journal.jsonl").exists()


def test_the_witness_cannot_be_built_by_hand_or_subclassed() -> None:
    with pytest.raises(TypeError):
        RestoreGateClosedWitness(True)
    with pytest.raises(TypeError):
        type("Forged", (RestoreGateClosedWitness,), {})


def test_the_witness_is_only_produced_after_the_gate_is_really_closed() -> None:
    engine = _RecordingEngine([], state=None)

    with pytest.raises(RestoreStateNotLeftPending):
        asyncio.run(close_restore_gate(engine))  # type: ignore[arg-type]


def test_validate_returns_n_with_the_checkpoint_ahead_and_touches_nothing(tmp_path: Path) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path, generation=9)
    before = checkpoint_file.read_bytes()

    validation = _validate(tmp_path)

    assert (validation.last_generation, validation.checkpoint_state, validation.checkpoint_generation) == (
        5, CheckpointState.USABLE, 9
    )
    assert validation.records_lost == 4
    assert checkpoint_file.read_bytes() == before
    assert not (tmp_path / "instance" / "journal.jsonl").exists()
    assert _superseded(checkpoint_file) == []
    assert "subject" not in repr(validation) and "journal_initialized" not in repr(validation)


def test_validate_and_write_agree_on_n(tmp_path: Path) -> None:
    _plant_ahead_checkpoint(tmp_path, generation=9)

    validated = _validate(tmp_path)
    written = _restored_rebuild(tmp_path)

    assert validated.records_lost == written.records_lost == 4
    assert validated.last_generation == written.last_generation


def test_validate_rejects_a_checkpoint_ahead_without_the_declaration(tmp_path: Path) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)

    with pytest.raises(JournalCheckpointMismatch, match="tail_truncated"):
        _validate(tmp_path, declared=False)

    assert _superseded(checkpoint_file) == [] and not (tmp_path / "instance" / "journal.jsonl").exists()


def test_validate_rejects_a_real_tail_replaced_even_with_the_declaration(tmp_path: Path) -> None:
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    _sign_checkpoint(checkpoint_file, _original_lines(5), 3, sha256="f" * 64)

    with pytest.raises(JournalCheckpointMismatch, match="tail_replaced"):
        _validate(tmp_path)


def test_validate_refuses_a_live_journal(tmp_path: Path) -> None:
    journal_file = tmp_path / "instance" / "journal.jsonl"
    journal_file.parent.mkdir()
    journal_file.write_text("x\n", encoding="utf-8")

    with pytest.raises(JournalRebuildError, match="ya existe"):
        _validate(tmp_path)


# --- Las tres protecciones del apartado, heredadas de la importacion (M25 P9, re-cierre) ---


def _leave_orphan_set_aside(tmp_path: Path, generation: int = 9) -> tuple[Path, Path]:
    """Deja lo que deja un Ctrl-C durante la escritura: apartado colgando y punto de control AUSENTE."""
    checkpoint_file = _plant_ahead_checkpoint(tmp_path, generation)
    orphan = set_aside_superseded_checkpoint(checkpoint_file, generation)
    return checkpoint_file, orphan


@pytest.mark.parametrize("declared", [True, False], ids=["with-declaration", "without-declaration"])
def test_an_orphan_set_aside_with_an_absent_checkpoint_fails_closed_and_writes_nothing(
    tmp_path: Path, declared: bool
) -> None:
    checkpoint_file, orphan = _leave_orphan_set_aside(tmp_path)

    with pytest.raises(JournalRebuildError, match="superseded-g9-") as raised:
        _restored_rebuild(tmp_path, declared=declared)

    assert "reconstruccion" in str(raised.value) and "importacion" in str(raised.value)
    assert not (tmp_path / "instance" / "journal.jsonl").exists()
    assert not checkpoint_file.exists() and orphan.exists() and _superseded(checkpoint_file) == [orphan]


def test_the_validate_only_entry_refuses_an_orphan_set_aside_too(tmp_path: Path) -> None:
    _leave_orphan_set_aside(tmp_path)

    with pytest.raises(JournalRebuildError, match="superseded-g9-"):
        _validate(tmp_path)


def test_an_orphan_set_aside_with_a_usable_checkpoint_proceeds(tmp_path: Path) -> None:
    checkpoint_file, orphan = _leave_orphan_set_aside(tmp_path)
    _sign_checkpoint(checkpoint_file, _original_lines(5), 5)

    result = _rebuild(tmp_path, 5)

    assert result.lines_rebuilt == 5 and orphan.exists()


def test_an_interruption_inside_the_set_aside_gives_the_checkpoint_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)
    original = checkpoint_file.read_bytes()

    def rename_then_interrupt(path: Path, generation: int) -> Path:
        set_aside_superseded_checkpoint(path, generation)
        raise KeyboardInterrupt

    monkeypatch.setattr(f"{REBUILD_MODULE}.set_aside_superseded_checkpoint", rename_then_interrupt)

    with pytest.raises(KeyboardInterrupt):
        _restored_rebuild(tmp_path)

    assert checkpoint_file.read_bytes() == original and _superseded(checkpoint_file) == []
    assert not (tmp_path / "instance" / "journal.jsonl").exists()


def test_a_reseed_that_neither_writes_nor_raises_is_reported_and_the_journal_is_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)
    monkeypatch.setattr(f"{REBUILD_MODULE}.write_checkpoint", lambda *_args, **_kwargs: None)

    result = _restored_rebuild(tmp_path)

    assert (result.checkpoint_set_aside, result.checkpoint_reseeded) == (True, False)
    # Sub-caso BENIGNO: no quedo nada en disco, asi que no hay contradiccion que niegue el arranque.
    assert result.checkpoint_left_contradicting is False
    journal_file = tmp_path / "instance" / "journal.jsonl"
    assert journal_file.read_text(encoding="utf-8") == "\n".join(_original_lines(5)) + "\n"
    assert not checkpoint_file.exists()
    _assert_startup_does_not_deny(tmp_path, checkpoint_file)


def test_a_reseed_that_leaves_a_contradicting_usable_checkpoint_is_flagged_and_the_startup_denies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.platform.security_journal.startup import JournalStartupRefused

    checkpoint_file = _plant_ahead_checkpoint(tmp_path)
    lines = _original_lines(5)

    def reseed_with_wrong_sha(path: Path, *_args: Any, **_kwargs: Any) -> None:
        _sign_checkpoint(path, lines, 5, sha256="f" * 64)

    monkeypatch.setattr(f"{REBUILD_MODULE}.write_checkpoint", reseed_with_wrong_sha)

    result = _restored_rebuild(tmp_path)

    assert (result.checkpoint_reseeded, result.checkpoint_left_contradicting) == (False, True)
    with pytest.raises(JournalStartupRefused):
        _assert_startup_does_not_deny(tmp_path, checkpoint_file)


def test_a_usable_checkpoint_legitimately_behind_with_the_right_sha_is_benign(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)
    lines = _original_lines(5)

    def reseed_behind(path: Path, *_args: Any, **_kwargs: Any) -> None:
        _sign_checkpoint(path, lines, 3)

    monkeypatch.setattr(f"{REBUILD_MODULE}.write_checkpoint", reseed_behind)

    result = _restored_rebuild(tmp_path)

    assert (result.checkpoint_reseeded, result.checkpoint_left_contradicting) == (False, False)
    _assert_startup_does_not_deny(tmp_path, checkpoint_file)


def test_the_result_rejects_a_contradicting_checkpoint_that_was_reseeded() -> None:
    with pytest.raises(ValueError, match="contradictorio y resembrado"):
        JournalRebuildResult(
            5, 5, CheckpointState.USABLE, 9, checkpoint_set_aside=True, records_lost=4,
            checkpoint_reseeded=True, checkpoint_left_contradicting=True,
        )


# --- M25 P9: el estado pendiente se deja ANTES de escribir el diario ---


class _Interrupt(BaseException):
    """Hace de Ctrl-C sin cortar la sesion de pytest: es `BaseException`, no `Exception`, como `KeyboardInterrupt`."""


class _StateResult:
    def __init__(self, state: str | None) -> None:
        self._state = state

    def scalar_one_or_none(self) -> str | None:
        return self._state


class _RecordingEngine:
    """Anota en `events` cada `UPDATE` que la orden intenta; `fail_with` lo hace fallar.

    Modela la fila unica: `state=None` es «la fila no esta en el volcado» (el `UPDATE` no afecta a nada); el `UPDATE`
    real solo mueve `idle` a `pending`, como el SQL de produccion. `state` queda al final para que la prueba lo lea."""

    def __init__(self, events: list[str], fail_with: BaseException | None = None, state: str | None = "idle") -> None:
        self.events = events
        self.fail_with = fail_with
        self.state = state

    def begin(self) -> Any:
        return self

    async def __aenter__(self) -> _RecordingEngine:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def execute(self, statement: object) -> _StateResult:
        if str(statement).startswith("UPDATE"):
            self.events.append("update")
            if self.fail_with is not None:
                raise self.fail_with
            if self.state == "idle":
                self.state = "pending"
        return _StateResult(self.state)


async def _rebuild_with_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, engine: _RecordingEngine, *, declared: bool = True
) -> JournalRebuildResult:
    async def read_fake_mirror(_engine: Any, _journal_file: Path) -> tuple[MirrorState, list[SimpleNamespace]]:
        return _mirror_state(5), _mirror_entries(5)

    monkeypatch.setattr(f"{REBUILD_MODULE}._read_mirror", read_fake_mirror)
    return await rebuild_journal_from_mirror(
        engine,  # type: ignore[arg-type]
        tmp_path / "instance" / "journal.jsonl",
        KEYRING,
        tmp_path / "keyring" / "journal.checkpoint",
        database_was_restored=declared,
    )


async def test_the_pending_state_is_left_before_the_journal_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    real_write = rebuild_journal_from_rows.__globals__["write_new_journal"]

    def recording_write(journal_file: Path, lines: list[str]) -> None:
        events.append("write")
        real_write(journal_file, lines)

    monkeypatch.setattr(f"{REBUILD_MODULE}.write_new_journal", recording_write)

    await _rebuild_with_engine(tmp_path, monkeypatch, _RecordingEngine(events))

    assert events == ["update", "write"]


async def test_a_journal_written_but_not_closed_still_leaves_the_state_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_release = _ExclusiveFileLock.release

    def release_then_fail(self: _ExclusiveFileLock) -> None:
        original_release(self)
        raise OSError("fallo al soltar el cerrojo")

    monkeypatch.setattr(_ExclusiveFileLock, "release", release_then_fail)
    events: list[str] = []

    with pytest.raises(JournalWrittenButNotClosed):
        await _rebuild_with_engine(tmp_path, monkeypatch, _RecordingEngine(events))

    assert events == ["update"]
    assert (tmp_path / "instance" / "journal.jsonl").read_text(encoding="utf-8") == "\n".join(_original_lines(5)) + "\n"


async def test_a_failed_write_after_the_pending_state_is_still_repeatable_with_the_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    real_write = rebuild_journal_from_rows.__globals__["write_new_journal"]
    attempts = {"count": 0}

    def fail_once(journal_file: Path, lines: list[str]) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise OSError("disco lleno")
        real_write(journal_file, lines)

    monkeypatch.setattr(f"{REBUILD_MODULE}.write_new_journal", fail_once)

    with pytest.raises(OSError, match="disco lleno"):
        await _rebuild_with_engine(tmp_path, monkeypatch, _RecordingEngine(events))
    # Con el orden anterior (escribir y luego el UPDATE) el fallo de escritura impedia el UPDATE y aqui habria [].
    assert events == ["update"]
    assert not (tmp_path / "instance" / "journal.jsonl").exists()

    result = await _rebuild_with_engine(tmp_path, monkeypatch, _RecordingEngine(events))

    assert result.lines_rebuilt == 5 and (tmp_path / "instance" / "journal.jsonl").exists()
    assert events == ["update", "update"]


@pytest.mark.parametrize(
    "failure", [ConnectionRefusedError("sin base"), _Interrupt()], ids=["exception", "base-exception"]
)
async def test_failing_to_leave_the_state_pending_writes_no_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    events: list[str] = []

    with pytest.raises(type(failure)):
        await _rebuild_with_engine(tmp_path, monkeypatch, _RecordingEngine(events, fail_with=failure))

    assert events == ["update"]
    assert not (tmp_path / "instance" / "journal.jsonl").exists()


async def test_without_the_declaration_the_state_is_never_touched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []

    result = await _rebuild_with_engine(tmp_path, monkeypatch, _RecordingEngine(events), declared=False)

    assert result.lines_rebuilt == 5 and events == []


async def test_a_validation_failure_does_not_leave_the_state_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Con la bandera ENCENDIDA y un rechazo que la bandera no cubre (cola sustituida): sin pre-validar, el UPDATE
    # se intentaria y la compuerta quedaria cerrada tras un rechazo.
    checkpoint_file = tmp_path / "keyring" / "journal.checkpoint"
    checkpoint_file.parent.mkdir()
    _sign_checkpoint(checkpoint_file, _original_lines(5), 3, sha256="f" * 64)
    events: list[str] = []

    with pytest.raises(JournalCheckpointMismatch, match="tail_replaced"):
        await _rebuild_with_engine(tmp_path, monkeypatch, _RecordingEngine(events), declared=True)

    assert events == []
    assert not (tmp_path / "instance" / "journal.jsonl").exists()


# --- M25 P9: el `UPDATE` se relee; que no lance no prueba que escribiera ---


async def test_a_missing_state_row_raises_and_writes_no_journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _RecordingEngine([], state=None)

    with pytest.raises(RestoreStateNotLeftPending):
        await _rebuild_with_engine(tmp_path, monkeypatch, engine)

    assert not (tmp_path / "instance" / "journal.jsonl").exists()


async def test_an_update_that_leaves_the_state_idle_raises(tmp_path: Path) -> None:
    class _InertEngine(_RecordingEngine):
        async def execute(self, statement: object) -> _StateResult:
            return _StateResult("idle")

    with pytest.raises(RestoreStateNotLeftPending):
        await leave_restore_pending(_InertEngine([]))  # type: ignore[arg-type]


async def test_from_idle_the_state_ends_pending() -> None:
    engine = _RecordingEngine([])

    await leave_restore_pending(engine)  # type: ignore[arg-type]

    assert engine.state == "pending"


@pytest.mark.parametrize("already", ["pending", "running", "failed"])
async def test_a_state_already_open_is_accepted_and_not_overwritten(already: str) -> None:
    engine = _RecordingEngine([], state=already)

    await leave_restore_pending(engine)  # type: ignore[arg-type]

    assert engine.state == already


def test_the_not_left_pending_error_is_a_repeatable_reconciliation_error() -> None:
    assert issubclass(RestoreStateNotLeftPending, JournalReconciliationError)
    assert not issubclass(RestoreStateNotLeftPending, JournalWrittenButNotClosed)


# --- M25 P9: el detector de apartados falla CERRADO si no puede listar el directorio ---


def _make_listing_fail(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    real_scandir = os.scandir

    def scandir_failing_for(path: Any = ".") -> Any:
        if Path(path) == directory:
            raise PermissionError("sin permiso de lectura")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir_failing_for)


def test_the_detector_fails_closed_when_the_directory_cannot_be_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkpoint_file, _orphan = _leave_orphan_set_aside(tmp_path)
    _make_listing_fail(monkeypatch, checkpoint_file.parent)

    with pytest.raises(OSError):
        incomplete_set_aside_refusal(checkpoint_file, CheckpointState.ABSENT)


def test_the_superseded_names_listing_raises_instead_of_returning_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkpoint_file, _orphan = _leave_orphan_set_aside(tmp_path)
    _make_listing_fail(monkeypatch, checkpoint_file.parent)

    with pytest.raises(OSError):
        superseded_checkpoint_names(checkpoint_file, 9)


def test_a_missing_directory_means_no_set_asides(tmp_path: Path) -> None:
    checkpoint_file = tmp_path / "no-such-directory" / "journal.checkpoint"

    assert superseded_checkpoint_names(checkpoint_file, 9) == set()
    assert incomplete_set_aside_refusal(checkpoint_file, CheckpointState.ABSENT) is None


@pytest.mark.parametrize("declared", [True, False], ids=["with-declaration", "without-declaration"])
def test_rebuild_fails_closed_and_writes_nothing_when_the_directory_cannot_be_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declared: bool
) -> None:
    checkpoint_file, orphan = _leave_orphan_set_aside(tmp_path)
    _make_listing_fail(monkeypatch, checkpoint_file.parent)

    with pytest.raises(JournalRebuildError, match="No se pudo comprobar"):
        _restored_rebuild(tmp_path, declared=declared)

    assert not (tmp_path / "instance" / "journal.jsonl").exists()
    assert orphan.exists()


def test_rebuild_fails_closed_when_the_directory_cannot_be_listed_before_setting_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkpoint_file = _plant_ahead_checkpoint(tmp_path)
    original = checkpoint_file.read_bytes()
    monkeypatch.setattr(f"{REBUILD_MODULE}.incomplete_set_aside_refusal", lambda *_args: None)
    _make_listing_fail(monkeypatch, checkpoint_file.parent)

    with pytest.raises(JournalRebuildError, match="No se pudo"):
        _restored_rebuild(tmp_path)

    assert checkpoint_file.read_bytes() == original
    assert not (tmp_path / "instance" / "journal.jsonl").exists()
