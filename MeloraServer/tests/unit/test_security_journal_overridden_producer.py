"""Planificador de `tombstones_overridden` (M25 P9): el lector que ya existe tiene que ver lo que se escribe.

Estas pruebas escriben la linea del override **directamente en el fichero** del diario, y resulta que eso es el
diseño correcto: la mitad que la anexaba por el espejo se retiro el 2026-11-25 al medir que no puede funcionar con
una base restaurada (ficha de P9 §0.3). Lo que queda aqui es el planificador puro y la ida y vuelta con el lector.
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.keyring import Keyring
from melora.platform.security_journal.format import GENESIS_PREV, build_line, parse_line, validate_chain
from melora.platform.security_journal import reconcile
from melora.platform.security_journal.writer import JournalCorrupt, JournalLockTimeout,_ExclusiveFileLock, append_lines_to_journal
from melora.platform.security_journal.reconcile import (
    TOMBSTONES_OVERRIDDEN_KIND,
    OverrideRecord,
    JournalReconciliationError,
    append_overridden_to_journal,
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


def _deleted_entry(digest: bytes, version: int) -> tuple[str, bytes, int, dict[str, Any]]:
    """Un `user_deleted` con el `payload["tombstone"]` que escribe el borrado real (ver `_tombstone_values`)."""
    return (
        "user_deleted",
        digest,
        version,
        {
            "tombstone": {
                "id": str(UUID(int=digest[0])),
                "subject_digest": digest.hex(),
                "digest_key_version": version,
                "pseudonym": f"deleted-user:{digest[0]:026X}",
                "deleted_at": "2026-11-20T00:00:00+00:00",
            }
        },
    )


def _lines_of(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def _journal_with_five_deleted(path: Path) -> None:
    """Generaciones 2..6: A(v1) B(v1) C(v2) D(v2) E(v1); la 1 es `journal_initialized`."""
    _write_journal(
        path,
        [
            _deleted_entry(DIGEST_A, 1),
            _deleted_entry(DIGEST_B, 1),
            _deleted_entry(DIGEST_C, 2),
            _deleted_entry(DIGEST_D, 2),
            _deleted_entry(DIGEST_E, 1),
        ],
    )


def test_el_lector_ve_lo_que_escribe_el_productor(tmp_path: Path) -> None:
    """Ida y vuelta: lo superado desaparece de los vigentes (por las dos versiones) y lo no elegido sobrevive."""
    journal_file = tmp_path / "journal.jsonl"
    _journal_with_five_deleted(journal_file)
    written = append_overridden_to_journal(journal_file, KEYRING, [2, 3, 4, 5], instance_id=INSTANCE)
    assert written == [7, 8]
    assert [r.subject_digest for r in read_effective_records(journal_file, KEYRING)] == [DIGEST_E]


def test_dos_versiones_dan_dos_lineas_encadenadas_y_la_cadena_valida(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    _journal_with_five_deleted(journal_file)
    before = _lines_of(journal_file)
    append_overridden_to_journal(journal_file, KEYRING, [2, 3, 4, 5], instance_id=INSTANCE)
    after = _lines_of(journal_file)
    assert after[: len(before)] == before
    new = [parse_line(line) for line in after[len(before) :]]
    assert [(f["generation"], f["kind"], f["digest_key_version"]) for f in new] == [
        (7, TOMBSTONES_OVERRIDDEN_KIND, 1),
        (8, TOMBSTONES_OVERRIDDEN_KIND, 2),
    ]
    assert new[0]["prev"] == parse_line(before[-1])["sha256"]
    assert new[1]["prev"] == new[0]["sha256"]
    assert new[0]["payload"] == {"subject_digests": [DIGEST_A.hex(), DIGEST_B.hex()]}
    assert new[1]["payload"] == {"subject_digests": [DIGEST_C.hex(), DIGEST_D.hex()]}
    assert validate_chain(after) == (8, new[1]["sha256"])


def test_la_generacion_sale_de_la_cola_del_fichero_y_no_de_ningun_contador(tmp_path: Path) -> None:
    """Se anexa dos veces: la segunda continua tras la cola que dejo la primera (7 -> 8, luego 9)."""
    journal_file = tmp_path / "journal.jsonl"
    _journal_with_five_deleted(journal_file)
    assert append_overridden_to_journal(journal_file, KEYRING, [2], instance_id=INSTANCE) == [7]
    assert append_overridden_to_journal(journal_file, KEYRING, [3], instance_id=INSTANCE) == [8]
    assert validate_chain(_lines_of(journal_file))[0] == 8


def test_una_generacion_que_no_es_un_user_deleted_vigente_falla_cerrado_sin_escribir(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    _journal_with_five_deleted(journal_file)
    append_overridden_to_journal(journal_file, KEYRING, [2], instance_id=INSTANCE)
    snapshot = journal_file.read_bytes()
    for not_effective in (1, 2, 99):  # initialized, ya superado, inexistente
        with pytest.raises(JournalReconciliationError) as error:
            append_overridden_to_journal(journal_file, KEYRING, [3, not_effective], instance_id=INSTANCE)
        assert not re.search(r"[0-9a-fA-F]{64}", str(error.value))
    assert journal_file.read_bytes() == snapshot


def test_un_digest_ajeno_a_los_vigentes_elegidos_falla_cerrado_sin_nombrarlo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defensa en profundidad: aunque el planificador colara un digest que no es de lo elegido, no se escribe."""
    journal_file = tmp_path / "journal.jsonl"
    _journal_with_five_deleted(journal_file)
    snapshot = journal_file.read_bytes()
    honest = plan_overridden_records

    def planner_with_stray(chosen: Any) -> Any:
        (record,) = honest(chosen)
        stray_payload = {"subject_digests": [*record.payload["subject_digests"], DIGEST_E.hex()]}
        return [OverrideRecord(record.subject_tombstone_id, record.digest_key_version, stray_payload)]

    monkeypatch.setattr(reconcile, "plan_overridden_records", planner_with_stray)
    with pytest.raises(JournalReconciliationError) as error:
        append_overridden_to_journal(journal_file, KEYRING, [2], instance_id=INSTANCE)
    assert not re.search(r"[0-9a-fA-F]{64}", str(error.value))
    assert journal_file.read_bytes() == snapshot


def test_un_diario_de_otra_instancia_no_se_toca(tmp_path: Path) -> None:
    """Guarda de instancia: con el volumen de otra instancia no se anexa nada (y el mensaje no nombra ids)."""
    journal_file = tmp_path / "journal.jsonl"
    _journal_with_five_deleted(journal_file)
    snapshot = journal_file.read_bytes()
    other_instance = UUID("22222222-2222-2222-2222-222222222222")
    with pytest.raises(JournalReconciliationError) as error:
        append_overridden_to_journal(journal_file, KEYRING, [2], instance_id=other_instance, disable_subjects=True)
    assert isinstance(error.value.__cause__, JournalCorrupt)
    assert str(other_instance) not in str(error.value) and str(INSTANCE) not in str(error.value)
    assert journal_file.read_bytes() == snapshot


def test_la_primitiva_de_escritura_retiene_el_cerrojo_mientras_construye_y_hace_fsync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_file = tmp_path / "journal.jsonl"
    _journal_with_five_deleted(journal_file)
    synced: list[int] = []
    real_fsync = os.fsync
    monkeypatch.setattr(os, "fsync", lambda descriptor: (synced.append(descriptor), real_fsync(descriptor))[1])
    contender = os.open(journal_file, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        locked_out: list[bool] = []

        def build_lines(tail: Any) -> list[str]:
            try:
                _ExclusiveFileLock(contender).acquire(timeout_seconds=0.05)
                locked_out.append(False)
            except JournalLockTimeout:
                locked_out.append(True)
            return []

        append_lines_to_journal(journal_file, build_lines)
        assert locked_out == [True]
        assert synced == []  # sin lineas no hay escritura ni fsync

        def build_one(tail: Any) -> list[str]:
            line, _ = build_line(
                kind="journal_initialized", instance_id=INSTANCE, generation=tail.last_generation + 1,
                at=datetime(2026, 11, 25, tzinfo=UTC), subject_digest=None, digest_key_version=None,
                payload={}, prev=tail.last_sha256,
            )
            return [line]

        append_lines_to_journal(journal_file, build_one)
        assert len(synced) == 1
    finally:
        os.close(contender)


def test_un_fichero_sin_user_deleted_vigente_falla_cerrado(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    _write_journal(journal_file, [])
    with pytest.raises(JournalReconciliationError):
        append_overridden_to_journal(journal_file, KEYRING, [1], instance_id=INSTANCE)


def test_una_seleccion_vacia_falla_cerrado(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    _journal_with_five_deleted(journal_file)
    snapshot = journal_file.read_bytes()
    with pytest.raises(JournalReconciliationError):
        append_overridden_to_journal(journal_file, KEYRING, [], instance_id=INSTANCE)
    assert journal_file.read_bytes() == snapshot


def test_el_productor_no_ejecuta_ninguna_sentencia_sobre_la_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("el productor no debe tocar el espejo")

    monkeypatch.setattr(Connection, "execute", forbidden)
    monkeypatch.setattr(AsyncConnection, "execute", forbidden)
    journal_file = tmp_path / "journal.jsonl"
    _journal_with_five_deleted(journal_file)
    assert append_overridden_to_journal(journal_file, KEYRING, [2, 4], instance_id=INSTANCE) == [7, 8]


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


def test_una_escritura_a_medias_devuelve_el_fichero_a_su_tamano_y_deja_el_fallo_repetible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from melora.platform.security_journal import writer

    journal_file = tmp_path / "journal.jsonl"
    _write_journal(journal_file, [])
    before = journal_file.read_bytes()

    def half_write(descriptor: int, data: bytes) -> None:
        os.write(descriptor, data[: len(data) // 2])
        raise OSError("disco lleno")

    monkeypatch.setattr(writer, "_write_fully", half_write)
    with pytest.raises(OSError, match="disco lleno"):
        append_lines_to_journal(journal_file, lambda _tail: ["{linea-a-medias}", "{otra}"])

    assert journal_file.read_bytes() == before


async def test_stage_rechaza_tombstones_overridden_porque_esa_linea_nace_en_el_fichero() -> None:
    from unittest.mock import AsyncMock

    from melora.platform.security_journal.writer import stage

    # Esta prueba SI protege: solo pasa si `stage` lanza con ese mensaje exacto, asi que quitar la guarda la deja
    # roja. Pero su rojo bajo mutacion NO es atribuible, y conviene saberlo antes de usarlo como evidencia: medido
    # el 2026-11-25, con la guarda desactivada el rojo sale como
    # `AttributeError: 'coroutine' object has no attribute 'subject_digest'`, o sea por la forma de este doble y no
    # por «no lanzo». Un doble completo daria el rojo limpio; no se ha hecho porque la proteccion ya esta.
    connection = AsyncMock()
    with pytest.raises(ValueError, match="nace en el fichero"):
        await stage(connection, TOMBSTONES_OVERRIDDEN_KIND, {}, user_id=INSTANCE)
    connection.execute.assert_not_called()
