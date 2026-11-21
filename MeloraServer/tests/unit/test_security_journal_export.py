"""Exportacion del diario de seguridad a una copia (M25 P2d-1)."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from melora.backup.errors import BackupError
from melora.platform.keyring import Keyring
from melora.platform.security_journal.checkpoint import checkpoint_mac
from melora.platform.security_journal.export import export_journal
from melora.platform.security_journal.format import GENESIS_PREV, build_line

INSTANCE = UUID("11111111-1111-1111-1111-111111111111")
KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})


def _write_journal(directory: Path, count: int = 4) -> list[str]:
    lines: list[str] = []
    prev = GENESIS_PREV
    for generation in range(1, count + 1):
        initial = generation == 1
        line, prev = build_line(
            kind="journal_initialized" if initial else "role_changed",
            instance_id=INSTANCE,
            generation=generation,
            at=datetime(2026, 11, 6, tzinfo=UTC),
            subject_digest=None if initial else bytes([generation]) * 32,
            digest_key_version=None if initial else 1,
            payload={},
            prev=prev,
        )
        lines.append(line)
    (directory / "journal.jsonl").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return lines


@pytest.fixture
def directories(tmp_path: Path) -> tuple[Path, Path]:
    journal = tmp_path / "journal"
    partial = tmp_path / "backup.partial"
    journal.mkdir()
    partial.mkdir()
    return journal, partial


def test_los_siete_campos_cuadran(directories: tuple[Path, Path]) -> None:
    journal, partial = directories
    lines = _write_journal(journal, 4)
    result = export_journal(journal, partial, KEYRING, str(INSTANCE))
    copied = partial / "journal.jsonl"
    assert result.file == "journal.jsonl"
    assert result.lines == 4
    assert result.last_generation == 4
    assert result.last_sha256 == build_last_hash(lines[-1])
    assert result.sha256 == hashlib.sha256(copied.read_bytes()).hexdigest()
    assert result.key_version == 1


def build_last_hash(last_line: str) -> str:
    import json

    return str(json.loads(last_line)["sha256"])


def test_el_fichero_copiado_existe_y_es_identico(directories: tuple[Path, Path]) -> None:
    journal, partial = directories
    _write_journal(journal)
    export_journal(journal, partial, KEYRING, str(INSTANCE))
    assert (partial / "journal.jsonl").read_bytes() == (journal / "journal.jsonl").read_bytes()


@pytest.mark.skipif(os.name == "nt", reason="los modos POSIX no se reflejan en Windows")
def test_el_fichero_copiado_nace_con_0600(directories: tuple[Path, Path]) -> None:
    journal, partial = directories
    _write_journal(journal)
    (journal / "journal.jsonl").chmod(0o644)
    export_journal(journal, partial, KEYRING, str(INSTANCE))
    assert (partial / "journal.jsonl").stat().st_mode & 0o777 == 0o600


def test_diario_ausente_es_backup_error(directories: tuple[Path, Path]) -> None:
    journal, partial = directories
    with pytest.raises(BackupError):
        export_journal(journal, partial, KEYRING, str(INSTANCE))


def test_diario_vacio_es_backup_error(directories: tuple[Path, Path]) -> None:
    journal, partial = directories
    (journal / "journal.jsonl").write_bytes(b"")
    with pytest.raises(BackupError):
        export_journal(journal, partial, KEYRING, str(INSTANCE))


def test_cadena_rota_es_backup_error(directories: tuple[Path, Path]) -> None:
    journal, partial = directories
    lines = _write_journal(journal, 5)
    lines[2] = lines[2].replace('"kind":"role_changed"', '"kind":"user_enabled"')
    (journal / "journal.jsonl").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    with pytest.raises(BackupError):
        export_journal(journal, partial, KEYRING, str(INSTANCE))


def test_el_mac_es_el_que_dice_ser_y_cambia_con_la_punta(tmp_path: Path) -> None:
    results = []
    for count in (3, 4):
        journal = tmp_path / f"j{count}"
        partial = tmp_path / f"p{count}"
        journal.mkdir()
        partial.mkdir()
        _write_journal(journal, count)
        results.append(export_journal(journal, partial, KEYRING, str(INSTANCE)))
    short, long = results
    assert short.mac == checkpoint_mac(KEYRING, short.last_generation, short.last_sha256, 1, str(INSTANCE))
    assert long.mac == checkpoint_mac(KEYRING, long.last_generation, long.last_sha256, 1, str(INSTANCE))
    assert short.mac != long.mac
