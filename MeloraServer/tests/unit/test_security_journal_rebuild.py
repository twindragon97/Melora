"""Reconstruccion del diario desde el espejo (M25 P9 S3, ADR-0004 §8.7). Nucleo sincrono, sin base."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from melora.platform.keyring import Keyring
from melora.platform.security_journal import writer as writer_module
from melora.platform.security_journal.checkpoint import CheckpointState, write_checkpoint
from melora.platform.security_journal.format import GENESIS_PREV, build_line, validate_chain
from melora.platform.security_journal.rebuild import (
    JournalCheckpointMismatch,
    JournalRebuildError,
    JournalRebuildResult,
    rebuild_journal_from_rows,
)
from melora.platform.security_journal.startup import MirrorState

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
