"""Pasos 1 y 2 de la reconciliacion: registros vigentes del diario (M25 P4-3)."""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from melora.platform.keyring import Keyring
from melora.platform.security_journal import reconcile
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.reconcile import JournalReconciliationError, read_effective_records

INSTANCE = UUID("11111111-1111-1111-1111-111111111111")
KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
DIGEST_A = b"\xaa" * 32
DIGEST_B = b"\xbb" * 32


def _write_journal(path: Path, entries: list[tuple[str, bytes | None, int, dict[str, Any]]]) -> list[str]:
    """`entries`: (kind, digest, key_version, payload); `journal_initialized` se antepone."""
    lines: list[str] = []
    prev = GENESIS_PREV
    for generation, (kind, digest, version, payload) in enumerate(
        [("journal_initialized", None, 0, {}), *entries], start=1
    ):
        line, prev = build_line(
            kind=kind,
            instance_id=INSTANCE,
            generation=generation,
            at=datetime(2026, 11, 6, tzinfo=UTC),
            subject_digest=digest,
            digest_key_version=None if digest is None else version,
            payload=payload,
            prev=prev,
        )
        lines.append(line)
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return lines


@pytest.fixture
def journal_file(tmp_path: Path) -> Path:
    return tmp_path / "journal.jsonl"


def test_varios_user_deleted_son_todos_vigentes(journal_file: Path) -> None:
    _write_journal(journal_file, [("user_deleted", DIGEST_A, 1, {}), ("user_deleted", DIGEST_B, 1, {})])
    records = read_effective_records(journal_file, KEYRING)
    assert [(r.generation, r.subject_digest) for r in records] == [(2, DIGEST_A), (3, DIGEST_B)]


def test_un_override_posterior_supera_solo_esos_digests(journal_file: Path) -> None:
    _write_journal(
        journal_file,
        [
            ("user_deleted", DIGEST_A, 1, {}),
            ("user_deleted", DIGEST_B, 1, {}),
            ("tombstones_overridden", DIGEST_A, 1, {}),
        ],
    )
    records = read_effective_records(journal_file, KEYRING)
    assert [r.subject_digest for r in records] == [DIGEST_B]


def test_el_override_tambien_lee_la_lista_del_payload(journal_file: Path) -> None:
    _write_journal(
        journal_file,
        [
            ("user_deleted", DIGEST_A, 1, {}),
            ("user_deleted", DIGEST_B, 1, {}),
            ("tombstones_overridden", DIGEST_A, 1, {"subject_digests": [DIGEST_B.hex()]}),
        ],
    )
    assert read_effective_records(journal_file, KEYRING) == []


def test_un_override_anterior_no_supera_un_borrado_posterior(journal_file: Path) -> None:
    _write_journal(
        journal_file,
        [
            ("user_deleted", DIGEST_A, 1, {}),
            ("tombstones_overridden", DIGEST_A, 1, {}),
            ("user_deleted", DIGEST_A, 1, {}),
        ],
    )
    records = read_effective_records(journal_file, KEYRING)
    assert [(r.generation, r.subject_digest) for r in records] == [(4, DIGEST_A)]


def test_cadena_rota_falla_cerrado(journal_file: Path) -> None:
    lines = _write_journal(journal_file, [("user_deleted", DIGEST_A, 1, {}), ("user_disabled", DIGEST_B, 1, {})])
    lines[2] = lines[2].replace('"kind":"user_disabled"', '"kind":"user_enabled"')
    journal_file.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    with pytest.raises(JournalReconciliationError, match="cadena"):
        read_effective_records(journal_file, KEYRING)


def test_falta_version_en_el_llavero_falla_cerrado(journal_file: Path) -> None:
    _write_journal(journal_file, [("user_deleted", DIGEST_A, 1, {}), ("user_deleted", DIGEST_B, 2, {})])
    with pytest.raises(JournalReconciliationError, match=r"\[2\]"):
        read_effective_records(journal_file, KEYRING)


def test_una_version_ausente_pero_superada_no_bloquea(journal_file: Path) -> None:
    _write_journal(
        journal_file,
        [("user_deleted", DIGEST_B, 2, {}), ("tombstones_overridden", DIGEST_B, 1, {})],
    )
    assert read_effective_records(journal_file, KEYRING) == []


class _FakeFcntl:
    """`fcntl` de mentira para ejercitar la rama POSIX en Windows: registra las llamadas a `flock`."""

    LOCK_SH, LOCK_EX, LOCK_NB, LOCK_UN = 1, 2, 4, 8

    def __init__(self, *, busy: bool = False) -> None:
        self.busy = busy
        self.calls: list[int] = []

    def flock(self, descriptor: int, operation: int) -> None:
        self.calls.append(operation)
        if self.busy and operation & self.LOCK_NB:
            raise BlockingIOError


def _as_posix(monkeypatch: pytest.MonkeyPatch, fake: _FakeFcntl) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "fcntl", fake)


def test_el_lector_toma_cerrojo_compartido_no_bloqueante_y_lo_suelta(
    journal_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_journal(journal_file, [("user_deleted", DIGEST_A, 1, {})])
    fake = _FakeFcntl()
    _as_posix(monkeypatch, fake)
    records = read_effective_records(journal_file, KEYRING)
    assert [r.subject_digest for r in records] == [DIGEST_A]
    assert fake.calls == [fake.LOCK_SH | fake.LOCK_NB, fake.LOCK_UN]


def test_si_el_escritor_retiene_el_cerrojo_el_lector_falla_cerrado(
    journal_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_journal(journal_file, [("user_deleted", DIGEST_A, 1, {})])
    _as_posix(monkeypatch, _FakeFcntl(busy=True))
    monkeypatch.setattr(reconcile, "LOCK_TIMEOUT_SECONDS", 0.1)
    with pytest.raises(JournalReconciliationError, match="bloqueo"):
        read_effective_records(journal_file, KEYRING)


@pytest.mark.skipif(sys.platform == "win32", reason="flock real solo en POSIX")
def test_flock_real_no_impide_leer_un_diario_de_solo_lectura_ni_a_otro_lector(journal_file: Path) -> None:
    import fcntl

    _write_journal(journal_file, [("user_deleted", DIGEST_A, 1, {})])
    journal_file.chmod(0o444)
    other_reader = os.open(journal_file, os.O_RDONLY)
    try:
        fcntl.flock(other_reader, fcntl.LOCK_SH)
        assert len(read_effective_records(journal_file, KEYRING)) == 1
    finally:
        os.close(other_reader)


def test_diario_ausente_o_vacio_falla_cerrado(journal_file: Path) -> None:
    with pytest.raises(JournalReconciliationError):
        read_effective_records(journal_file, KEYRING)
    journal_file.write_bytes(b"")
    with pytest.raises(JournalReconciliationError):
        read_effective_records(journal_file, KEYRING)
