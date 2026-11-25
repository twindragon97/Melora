"""Productor de `tombstones_overridden` (M25 P9 S1): el lector que ya existe tiene que ver lo que se escribe."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from melora.platform.keyring import Keyring
from melora.platform.security_journal.format import GENESIS_PREV, JournalFormatError, build_line
from melora.platform.security_journal.writer import stage
from melora.platform.security_journal.reconcile import (
    TOMBSTONES_OVERRIDDEN_KIND,
    JournalReconciliationError,
    plan_overridden_records,
    read_effective_records,
    stage_tombstones_overridden,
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
            (TOMBSTONES_OVERRIDDEN_KIND, _digest_of(record.subject_tombstone_id), record.digest_key_version, record.payload)
            for record in overrides
        ],
    )
    assert [r.subject_digest for r in read_effective_records(journal_file, KEYRING)] == [DIGEST_E]


def _digest_of(tombstone_id: UUID) -> bytes:
    """Inverso de `_tombstone`: el digest de prueba que lleva ese id."""
    return bytes([tombstone_id.int]) * 32


def test_un_borrado_posterior_al_override_vuelve_a_ser_vigente(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    (record,) = plan_overridden_records([_tombstone(DIGEST_A, 1), _tombstone(DIGEST_B, 1)])
    _write_journal(
        journal_file,
        [
            ("user_deleted", DIGEST_A, 1, {}),
            ("user_deleted", DIGEST_B, 1, {}),
            (TOMBSTONES_OVERRIDDEN_KIND, _digest_of(record.subject_tombstone_id), record.digest_key_version, record.payload),
            ("user_deleted", DIGEST_B, 1, {}),
        ],
    )
    assert [(r.generation, r.subject_digest) for r in read_effective_records(journal_file, KEYRING)] == [
        (5, DIGEST_B)
    ]


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def one(self) -> Any:
        return self._rows[0]

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def all(self) -> list[Any]:
        return self._rows


def _fake_row(**columns: Any) -> Any:
    return type("Row", (), columns)()


class _FakeConnection:
    """Una `user_tombstone` en memoria y el espejo: registra los `INSERT` y las subidas del contador."""

    def __init__(self, journal_generation: int, tombstones: list[tuple[UUID, bytes, int]]) -> None:
        self._journal_generation = journal_generation
        self._tombstones = {tombstone_id: (digest, version) for tombstone_id, digest, version in tombstones}
        self.inserts: list[dict[str, Any]] = []
        self.counter_updates: list[int] = []
        self.statements: list[str] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(statement)
        self.statements.append(sql)
        assert params is not None or "FOR UPDATE" in sql
        if "FROM public.user_tombstone WHERE subject_digest IN" in sql:
            assert params is not None
            known = {digest for digest, _ in self._tombstones.values()}
            return _FakeResult([_fake_row(subject_digest=digest) for digest in params["digests"] if digest in known])
        if "FOR UPDATE" in sql:
            return _FakeResult([_fake_row(journal_generation=self._journal_generation)])
        if "FROM public.user_tombstone WHERE id IN" in sql:
            assert params is not None
            return _FakeResult(
                [
                    _fake_row(id=tombstone_id, subject_digest=self._tombstones[tombstone_id][0],
                         digest_key_version=self._tombstones[tombstone_id][1])
                    for tombstone_id in params["tombstone_ids"]
                    if tombstone_id in self._tombstones
                ]
            )
        if "FROM public.user_tombstone WHERE id = :tombstone_id" in sql:
            assert params is not None
            digest, version = self._tombstones[params["tombstone_id"]]
            return _FakeResult([_fake_row(subject_digest=digest, digest_key_version=version)])
        if sql.startswith("UPDATE security_journal_state"):
            assert params is not None
            self.counter_updates.append(params["generation"])
            self._journal_generation = params["generation"]
        elif sql.startswith("INSERT INTO security_journal_entry"):
            assert params is not None
            self.inserts.append(params)
        return _FakeResult([])


def _run_stage(connection: _FakeConnection, ids: list[UUID]) -> list[int]:
    return asyncio.run(stage_tombstones_overridden(connection, ids))  # type: ignore[arg-type]


def test_el_espejo_recibe_una_fila_por_version_con_el_digest_leido_de_la_base() -> None:
    tombstones = [_tombstone(DIGEST_B, 1), _tombstone(DIGEST_A, 1), _tombstone(DIGEST_C, 2)]
    connection = _FakeConnection(7, tombstones)
    generations = _run_stage(connection, [tombstone_id for tombstone_id, _, _ in tombstones])
    assert generations == [8, 9]
    assert connection.counter_updates == [8, 9]
    assert [
        (row["kind"], row["subject_digest"], row["digest_key_version"], row["tombstone_id"], row["payload"])
        for row in connection.inserts
    ] == [
        (
            TOMBSTONES_OVERRIDDEN_KIND, DIGEST_A, 1, _tombstone(DIGEST_A, 1)[0],
            '{"subject_digests": ["%s", "%s"]}' % (DIGEST_A.hex(), DIGEST_B.hex()),
        ),
        (
            TOMBSTONES_OVERRIDDEN_KIND, DIGEST_C, 2, _tombstone(DIGEST_C, 2)[0],
            '{"subject_digests": ["%s"]}' % DIGEST_C.hex(),
        ),
    ]


def test_un_diario_sin_arranque_recibe_primero_journal_initialized() -> None:
    tombstone = _tombstone(DIGEST_A, 1)
    connection = _FakeConnection(0, [tombstone])
    assert _run_stage(connection, [tombstone[0]]) == [2]
    assert [row["kind"] for row in connection.inserts] == ["journal_initialized", TOMBSTONES_OVERRIDDEN_KIND]


def test_un_tombstone_inexistente_o_una_seleccion_vacia_no_tocan_el_espejo() -> None:
    connection = _FakeConnection(3, [_tombstone(DIGEST_A, 1)])
    for ids in ([], [UUID(int=999)], [UUID(int=DIGEST_A[0]), UUID(int=999)]):
        with pytest.raises(JournalReconciliationError):
            _run_stage(connection, ids)
    assert connection.inserts == [] and connection.counter_updates == []


def test_ids_que_no_son_uuid_fallan_cerrado_antes_de_tocar_la_base() -> None:
    connection = _FakeConnection(3, [_tombstone(DIGEST_A, 1)])
    with pytest.raises(JournalReconciliationError, match="UUID"):
        _run_stage(connection, [UUID(int=DIGEST_A[0]), "no-uuid"])  # type: ignore[list-item]
    assert connection.statements == []


def test_stage_rechaza_un_payload_con_un_digest_que_no_esta_en_user_tombstone() -> None:
    """La mitad que llega por parametro: el sujeto es real, pero el payload intenta superar un digest ajeno."""
    subject = _tombstone(DIGEST_A, 1)
    connection = _FakeConnection(3, [subject])
    payload = {"subject_digests": [DIGEST_A.hex(), DIGEST_E.hex()]}
    with pytest.raises(JournalFormatError) as error:
        asyncio.run(stage(connection, TOMBSTONES_OVERRIDDEN_KIND, payload, tombstone_id=subject[0]))  # type: ignore[arg-type]
    assert not re.search(r"[0-9a-fA-F]{64}", str(error.value))
    assert connection.inserts == [] and connection.counter_updates == []


@pytest.mark.parametrize(
    "listed",
    ["no es lista", [DIGEST_A.hex().upper()], [DIGEST_A.hex()[:-2]], ["zz" * 32], [123], [None]],
)
def test_stage_rechaza_un_payload_con_subject_digests_mal_formado(listed: Any) -> None:
    subject = _tombstone(DIGEST_A, 1)
    connection = _FakeConnection(3, [subject])
    with pytest.raises(JournalFormatError) as error:
        asyncio.run(
            stage(connection, TOMBSTONES_OVERRIDDEN_KIND, {"subject_digests": listed}, tombstone_id=subject[0])  # type: ignore[arg-type]
        )
    assert not re.search(r"[0-9a-fA-F]{64}", str(error.value))
    assert connection.inserts == []


def test_stage_sin_tombstone_id_falla_para_tombstones_overridden() -> None:
    """El sujeto de este tipo es un tombstone: sin id, `stage` se niega en vez de leer otra tabla."""
    connection = _FakeConnection(3, [])
    with pytest.raises(ValueError, match="exige tombstone_id"):
        asyncio.run(stage(connection, TOMBSTONES_OVERRIDDEN_KIND, {}))  # type: ignore[arg-type]
