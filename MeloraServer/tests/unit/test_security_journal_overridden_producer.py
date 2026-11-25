"""Planificador de `tombstones_overridden` (M25 P9): el lector que ya existe tiene que ver lo que se escribe.

Estas pruebas escriben la linea del override **directamente en el fichero** del diario, y resulta que eso es el
diseño correcto: la mitad que la anexaba por el espejo se retiro el 2026-11-25 al medir que no puede funcionar con
una base restaurada (ficha de P9 §0.3). Lo que queda aqui es el planificador puro y la ida y vuelta con el lector.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from melora.platform.keyring import Keyring
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.reconcile import (
    TOMBSTONES_OVERRIDDEN_KIND,
    JournalReconciliationError,
    plan_overridden_records,
    read_effective_records,
)

INSTANCE = UUID("11111111-1111-1111-1111-111111111111")
KEYRING = Keyring(active_version=2, keys_by_version={1: bytes(range(32)), 2: bytes(range(1, 33))})
DIGEST_A = b"\x0a" * 32
DIGEST_B = b"\x0b" * 32
DIGEST_C = b"\x0c" * 32
DIGEST_D = b"\x0d" * 32
DIGEST_E = b"\x0e" * 32


def _write_journal(path: Path, entries: list[tuple[str, bytes | None, int | None, dict[str, Any]]]) -> None:
    lines: list[str] = []
    prev = GENESIS_PREV
    for generation, (kind, digest, version, payload) in enumerate(
        [("journal_initialized", None, None, {}), *entries], start=1
    ):
        line, prev = build_line(
            kind=kind,
            instance_id=INSTANCE,
            generation=generation,
            at=datetime(2026, 11, 25, tzinfo=UTC),
            subject_digest=digest,
            digest_key_version=version,
            payload=payload,
            prev=prev,
        )
        lines.append(line)
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def _tombstone(digest: bytes, version: int) -> tuple[UUID, bytes, int]:
    """Un tombstone de prueba: el id sale del primer byte del digest, para que sea legible y determinista."""
    return UUID(int=digest[0]), digest, version


def _digest_of(tombstone_id: UUID) -> bytes:
    """Inverso de `_tombstone`: el digest de prueba que lleva ese id."""
    return bytes([tombstone_id.int]) * 32


def test_una_sola_version_da_una_linea_con_el_menor_como_sujeto_y_todos_en_la_lista() -> None:
    records = plan_overridden_records([_tombstone(DIGEST_C, 1), _tombstone(DIGEST_A, 1), _tombstone(DIGEST_B, 1)])
    assert len(records) == 1
    assert records[0].subject_tombstone_id == _tombstone(DIGEST_A, 1)[0]
    assert records[0].digest_key_version == 1
    assert records[0].payload == {"subject_digests": [DIGEST_A.hex(), DIGEST_B.hex(), DIGEST_C.hex()]}


def test_dos_versiones_dan_dos_lineas_sin_perder_ningun_digest() -> None:
    records = plan_overridden_records(
        [_tombstone(DIGEST_D, 2), _tombstone(DIGEST_B, 1), _tombstone(DIGEST_C, 2), _tombstone(DIGEST_A, 1)]
    )
    assert [(r.digest_key_version, r.subject_tombstone_id) for r in records] == [
        (1, _tombstone(DIGEST_A, 1)[0]),
        (2, _tombstone(DIGEST_C, 2)[0]),
    ]
    assert records[0].payload == {"subject_digests": [DIGEST_A.hex(), DIGEST_B.hex()]}
    assert records[1].payload == {"subject_digests": [DIGEST_C.hex(), DIGEST_D.hex()]}
    listed = {digest for record in records for digest in record.payload["subject_digests"]}
    assert listed == {d.hex() for d in (DIGEST_A, DIGEST_B, DIGEST_C, DIGEST_D)}


def test_el_sujeto_es_determinista_y_no_depende_del_orden_ni_de_los_repetidos() -> None:
    first = plan_overridden_records([_tombstone(DIGEST_B, 1), _tombstone(DIGEST_A, 1), _tombstone(DIGEST_C, 2)])
    second = plan_overridden_records(
        [_tombstone(DIGEST_C, 2), _tombstone(DIGEST_A, 1), _tombstone(DIGEST_B, 1), _tombstone(DIGEST_A, 1)]
    )
    assert first == second


@pytest.mark.parametrize(
    "chosen",
    [
        [],
        [("no-uuid", DIGEST_A, 1)],
        [(UUID(int=1), b"\x01" * 31, 1)],
        [(UUID(int=1), "aa" * 32, 1)],
        [(UUID(int=1), DIGEST_A, 0)],
        [(UUID(int=1), DIGEST_A, True)],
        [(UUID(int=1), DIGEST_A, "1")],
    ],
)
def test_una_seleccion_mal_formada_falla_cerrado_sin_nombrar_digests(chosen: list[Any]) -> None:
    with pytest.raises(JournalReconciliationError) as error:
        plan_overridden_records(chosen)
    assert not re.search(r"[0-9a-fA-F]{64}", str(error.value))


def test_el_lector_ve_lo_que_escribe_el_productor(tmp_path: Path) -> None:
    """Ida y vuelta: lo superado desaparece de los vigentes (por las dos versiones) y lo no elegido sobrevive."""
    journal_file = tmp_path / "journal.jsonl"
    deleted = [
        (DIGEST_A, 1),
        (DIGEST_B, 1),
        (DIGEST_C, 2),
        (DIGEST_D, 2),
        (DIGEST_E, 1),
    ]
    overrides = plan_overridden_records(
        [_tombstone(DIGEST_A, 1), _tombstone(DIGEST_B, 1), _tombstone(DIGEST_C, 2), _tombstone(DIGEST_D, 2)]
    )
    _write_journal(
        journal_file,
        [("user_deleted", digest, version, {}) for digest, version in deleted]
        + [
            (
                TOMBSTONES_OVERRIDDEN_KIND,
                _digest_of(record.subject_tombstone_id),
                record.digest_key_version,
                record.payload,
            )
            for record in overrides
        ],
    )
    assert [r.subject_digest for r in read_effective_records(journal_file, KEYRING)] == [DIGEST_E]


def test_un_borrado_posterior_al_override_vuelve_a_ser_vigente(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    (record,) = plan_overridden_records([_tombstone(DIGEST_A, 1), _tombstone(DIGEST_B, 1)])
    _write_journal(
        journal_file,
        [
            ("user_deleted", DIGEST_A, 1, {}),
            ("user_deleted", DIGEST_B, 1, {}),
            (
                TOMBSTONES_OVERRIDDEN_KIND,
                _digest_of(record.subject_tombstone_id),
                record.digest_key_version,
                record.payload,
            ),
            ("user_deleted", DIGEST_B, 1, {}),
        ],
    )
    assert [(r.generation, r.subject_digest) for r in read_effective_records(journal_file, KEYRING)] == [
        (5, DIGEST_B)
    ]
