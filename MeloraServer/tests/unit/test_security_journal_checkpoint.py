"""Lector tipado y clasificador del checkpoint del diario de seguridad (M25 P5)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from melora.platform.keyring import Keyring
from melora.platform.security_journal import startup
from melora.platform.security_journal.format import GENESIS_PREV
from melora.platform.security_journal.checkpoint import (
    CheckpointReading,
    CheckpointState,
    CheckpointVerdict,
    UnverifiableReason,
    checkpoint_contradicts_journal,
    classify_checkpoint,
    read_checkpoint,
    write_checkpoint,
)
from melora.platform.security_journal.startup import (
    JournalStartupRefused,
    MirrorState,
    verify_checkpoint_against_tail,
)
from melora.platform.security_journal.writer import _FileTail

INSTANCE = "instance-a"
OWNER_SHA = "7e5908" + "0" * 52 + "962d"


def _keyring() -> Keyring:
    return Keyring(active_version=1, keys_by_version={1: b"\x01" * 32})


def _written(tmp_path: Path) -> Path:
    path = tmp_path / "journal.checkpoint"
    write_checkpoint(
        path, _keyring(), 45, OWNER_SHA, INSTANCE, sha256_at_generation=lambda generation: None, contrasted_after=0
    )
    return path


def _tampered(path: Path, **changes: object) -> None:
    stored = json.loads(path.read_bytes())
    stored.update(changes)
    path.write_text(json.dumps(stored), encoding="utf-8")


# --- clasificador ---


def _classify(
    checkpoint_generation: int, checkpoint_sha256: str, last_file_generation: int, file_sha256: str | None
) -> CheckpointVerdict:
    return classify_checkpoint(
        checkpoint_generation=checkpoint_generation,
        checkpoint_sha256=checkpoint_sha256,
        last_file_generation=last_file_generation,
        sha256_at_checkpoint_generation=file_sha256,
    )


def test_owner_real_case_equal_tail_is_correct() -> None:
    verdict = classify_checkpoint(
        checkpoint_generation=45,
        checkpoint_sha256=OWNER_SHA,
        last_file_generation=45,
        sha256_at_checkpoint_generation=OWNER_SHA,
    )
    assert verdict is CheckpointVerdict.CORRECT


def test_checkpoint_legitimately_behind_with_matching_sha_is_correct() -> None:
    verdict = _classify(40, "aa", 45, "aa")
    assert verdict is CheckpointVerdict.CORRECT


def test_checkpoint_ahead_of_file_is_truncated_tail() -> None:
    assert _classify(46, "aa", 45, None) is CheckpointVerdict.TAIL_TRUNCATED


def test_same_generation_other_sha_is_replaced_tail() -> None:
    assert _classify(45, "aa", 45, "bb") is CheckpointVerdict.TAIL_REPLACED


def test_lower_generation_other_sha_is_replaced_tail() -> None:
    # Trunco por debajo de G y reescribo hasta una generacion mayor: solo el sha lo delata.
    assert _classify(40, "aa", 60, "bb") is CheckpointVerdict.TAIL_REPLACED


def test_missing_line_inside_range() -> None:
    assert _classify(40, "aa", 45, None) is CheckpointVerdict.LINE_MISSING


def test_classifier_rejects_positional_arguments() -> None:
    # Los dos enteros intercambiados invertirian en silencio la comprobacion de truncamiento.
    with pytest.raises(TypeError):
        classify_checkpoint(45, "aa", 45, "aa")  # type: ignore[misc]


def test_contradiction_only_counts_for_a_usable_checkpoint_that_startup_would_refuse() -> None:
    shas = {40: "aa", 45: "cc"}
    usable_behind_correct = CheckpointReading(CheckpointState.USABLE, generation=40, sha256="aa")
    usable_replaced = CheckpointReading(CheckpointState.USABLE, generation=40, sha256="zz")
    usable_ahead = CheckpointReading(CheckpointState.USABLE, generation=46, sha256="aa")

    def contradicts(reading: CheckpointReading) -> bool:
        return checkpoint_contradicts_journal(reading, last_file_generation=45, sha256_at_generation=shas.get)

    assert contradicts(usable_behind_correct) is False  # por detras con el sha correcto: benigno
    assert contradicts(usable_replaced) is True
    assert contradicts(usable_ahead) is True
    assert contradicts(CheckpointReading(CheckpointState.ABSENT)) is False
    # Con generacion y sha rellenos: lo que lo hace benigno es el estado, no la falta de campos.
    unverifiable = CheckpointReading(
        CheckpointState.UNVERIFIABLE, generation=40, sha256="zz", reason=UnverifiableReason.INVALID_MAC
    )
    assert contradicts(unverifiable) is False


def test_contradiction_is_true_when_the_checkpoint_line_is_missing_inside_the_range() -> None:
    # LINE_MISSING: USABLE por detras (41 < 45) cuya linea no existe en el fichero.
    reading = CheckpointReading(CheckpointState.USABLE, generation=41, sha256="aa")
    assert checkpoint_contradicts_journal(reading, last_file_generation=45, sha256_at_generation={45: "cc"}.get) is True


def test_contradiction_looks_up_the_sha_of_the_checkpoint_generation_not_of_the_tail() -> None:
    # Con generation < cola, un error de indice (preguntar por la cola) leeria "cc" y daria otro veredicto.
    shas = {40: "aa", 45: "cc"}
    asked: list[int] = []

    def sha_at(generation: int) -> str | None:
        asked.append(generation)
        return shas.get(generation)

    reading = CheckpointReading(CheckpointState.USABLE, generation=40, sha256="aa")
    assert checkpoint_contradicts_journal(reading, last_file_generation=45, sha256_at_generation=sha_at) is False
    assert asked == [40]
    other_sha = CheckpointReading(CheckpointState.USABLE, generation=40, sha256="cc")
    assert checkpoint_contradicts_journal(other_sha, last_file_generation=45, sha256_at_generation=shas.get) is True


_TAIL_SHAS = {40: "aa", 45: "cc"}
_STARTUP_CASES = {
    "behind_correct": CheckpointReading(CheckpointState.USABLE, generation=40, sha256="aa"),
    "at_tail_correct": CheckpointReading(CheckpointState.USABLE, generation=45, sha256="cc"),
    "tail_truncated": CheckpointReading(CheckpointState.USABLE, generation=46, sha256="aa"),
    "tail_replaced_behind": CheckpointReading(CheckpointState.USABLE, generation=40, sha256="zz"),
    "tail_replaced_at_tail": CheckpointReading(CheckpointState.USABLE, generation=45, sha256="zz"),
    "line_missing": CheckpointReading(CheckpointState.USABLE, generation=41, sha256="aa"),
    "absent": CheckpointReading(CheckpointState.ABSENT),
    "unverifiable": CheckpointReading(
        CheckpointState.UNVERIFIABLE, generation=40, sha256="zz", reason=UnverifiableReason.INVALID_MAC
    ),
}


@pytest.mark.parametrize("case", list(_STARTUP_CASES))
def test_contradiction_helper_says_exactly_what_startup_decides(
    case: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # El helper es la forma booleana de lo que decide `verify_checkpoint_against_tail`, que tiene su propia puerta
    # porque necesita el veredicto para elegir el mensaje. Esta prueba ata las dos copias: True <=> el arranque se niega.
    reading = _STARTUP_CASES[case]
    monkeypatch.setattr(startup, "_sha256_at_generation", lambda journal_file, generation: _TAIL_SHAS.get(generation))
    tail = _FileTail(last_generation=45, last_sha256=_TAIL_SHAS[45], instance_id=INSTANCE)
    state = MirrorState(instance_id=INSTANCE, generation=45, max_journaled_generation=45)

    try:
        verify_checkpoint_against_tail(state, reading, tail, tmp_path / "journal", tmp_path / "journal.checkpoint")
        startup_refuses = False
    except JournalStartupRefused:
        startup_refuses = True

    helper = checkpoint_contradicts_journal(reading, last_file_generation=45, sha256_at_generation=_TAIL_SHAS.get)
    assert helper is startup_refuses
    assert startup_refuses is (case in {"tail_truncated", "tail_replaced_behind", "tail_replaced_at_tail", "line_missing"})


_EMPTY_TAILS = {
    "tail_none": None,
    # Lo que `_read_tail` devuelve de verdad para un fichero vacio.
    "empty_file_tail": _FileTail(0, GENESIS_PREV),
    # Cola con lineas pero sin `instance_id`: el arranque la trata como vacia y fuerza `last_generation = 0`.
    "tail_with_lines_but_no_instance_id": _FileTail(last_generation=45, last_sha256="cc", instance_id=None),
}
# Cola vacia: el arranque fuerza `last_generation = 0`, asi que un USABLE con otra generacion se niega, y
# ausente/inverificable no. Quien llame al helper debe pasar `last_file_generation=0`. NO se cubre un USABLE con
# generacion 0 y sha GENESIS_PREV: en ese punto los dos lados divergen —`verify_checkpoint_against_tail` lo da por
# CORRECT y `checkpoint_contradicts_journal` dice que contradice— y esa divergencia ya no es alcanzable escribiendo:
# `write_checkpoint` se niega a atestiguar un diario vacio (guarda de `checkpoint.py`, 2026-11-30). El estado nace del
# DISCO, asi que el arranque sigue teniendo que aguantarlo y por eso no se quita la cobertura de los demas casos.
# `usable_at_the_ignored_tail` es el que distingue de verdad el forzado: coincide con la cola ignorada (45, "cc"),
# asi que sin forzar el arranque lo daria por CORRECT.
_EMPTY_TAIL_CASES = {
    "usable_gen_40": (CheckpointReading(CheckpointState.USABLE, generation=40, sha256="aa"), True),
    "usable_gen_0_other_sha": (CheckpointReading(CheckpointState.USABLE, generation=0, sha256="aa"), True),
    "usable_at_the_ignored_tail": (CheckpointReading(CheckpointState.USABLE, generation=45, sha256="cc"), True),
    "absent": (CheckpointReading(CheckpointState.ABSENT), False),
    "unverifiable": (
        CheckpointReading(CheckpointState.UNVERIFIABLE, generation=40, sha256="zz", reason=UnverifiableReason.INVALID_MAC),
        False,
    ),
}


@pytest.mark.parametrize("case", list(_EMPTY_TAIL_CASES))
@pytest.mark.parametrize("tail_kind", list(_EMPTY_TAILS))
def test_contradiction_helper_agrees_with_startup_on_an_empty_tail(
    tail_kind: str, case: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reading, expected_refusal = _EMPTY_TAIL_CASES[case]
    monkeypatch.setattr(startup, "_sha256_at_generation", lambda journal_file, generation: None)
    state = MirrorState(instance_id=INSTANCE, generation=0, max_journaled_generation=None)

    try:
        verify_checkpoint_against_tail(
            state, reading, _EMPTY_TAILS[tail_kind], tmp_path / "journal", tmp_path / "journal.checkpoint"
        )
        startup_refuses = False
    except JournalStartupRefused:
        startup_refuses = True

    helper = checkpoint_contradicts_journal(reading, last_file_generation=0, sha256_at_generation=lambda g: None)
    assert helper is startup_refuses
    assert startup_refuses is expected_refusal


# --- lector ---


def test_read_usable(tmp_path: Path) -> None:
    reading = read_checkpoint(_written(tmp_path), _keyring(), INSTANCE)
    assert reading.state is CheckpointState.USABLE
    assert (reading.generation, reading.sha256, reading.reason) == (45, OWNER_SHA, None)


def test_read_absent(tmp_path: Path) -> None:
    reading = read_checkpoint(tmp_path / "nope", _keyring(), INSTANCE)
    assert reading.state is CheckpointState.ABSENT
    assert reading.generation is None


def test_read_invalid_mac(tmp_path: Path) -> None:
    path = _written(tmp_path)
    _tampered(path, last_generation=999)
    reading = read_checkpoint(path, _keyring(), INSTANCE)
    assert reading.state is CheckpointState.UNVERIFIABLE
    assert reading.reason is UnverifiableReason.INVALID_MAC
    assert reading.generation is None


def test_read_other_instance(tmp_path: Path) -> None:
    reading = read_checkpoint(_written(tmp_path), _keyring(), "instance-b")
    assert reading.state is CheckpointState.UNVERIFIABLE
    assert reading.reason is UnverifiableReason.OTHER_INSTANCE


def test_read_unknown_key_version(tmp_path: Path) -> None:
    path = _written(tmp_path)
    _tampered(path, key_version=2)
    reading = read_checkpoint(path, _keyring(), INSTANCE)
    assert reading.reason is UnverifiableReason.UNKNOWN_KEY_VERSION


@pytest.mark.parametrize("key_version", ["1", True])
def test_read_non_integer_key_version_is_unreadable(tmp_path: Path, key_version: object) -> None:
    path = _written(tmp_path)
    _tampered(path, key_version=key_version)
    assert read_checkpoint(path, _keyring(), INSTANCE).reason is UnverifiableReason.UNREADABLE


def test_read_unknown_format_version(tmp_path: Path) -> None:
    path = _written(tmp_path)
    _tampered(path, v=99)
    reading = read_checkpoint(path, _keyring(), INSTANCE)
    assert reading.reason is UnverifiableReason.UNKNOWN_FORMAT_VERSION


@pytest.mark.parametrize("content", [b"not json", b"[1]", b'{"v": 1}'])
def test_read_garbage_is_unreadable(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "journal.checkpoint"
    path.write_bytes(content)
    reading = read_checkpoint(path, _keyring(), INSTANCE)
    assert reading.state is CheckpointState.UNVERIFIABLE
    assert reading.reason is UnverifiableReason.UNREADABLE


def test_read_deeply_nested_json_is_unreadable_and_does_not_raise(tmp_path: Path) -> None:
    """La siembra lleva holgura Y precondicion, y las dos hacen falta (lo midio la revision).

    Medido en esta maquina: con 2995 niveles `json.loads` da `JSONDecodeError`, que **es un `ValueError`** y por
    tanto ya lo atrapaba la tupla ANTERIOR; la rama nueva solo se ejercita desde ~3000. O sea que el margen de la
    primera version era de CINCO niveles, y en un build con el contador del escaner algo mas alto --y produccion es
    Linux en Docker, no esta maquina-- la prueba habria seguido verde **sin tocar la rama que dice probar**.

    De ahi las dos cosas: 20 000 niveles (seis veces el borde, y aun muy por debajo del tope de 64 KiB que
    `read_checkpoint` comprueba antes) y un `pytest.raises` que **afirma la precondicion**. Si algun dia la siembra
    deja de provocar `RecursionError`, esto falla con un motivo legible en vez de pasar en vacio.
    """
    payload = b"[" * 20_000
    assert len(payload) < 64 * 1024, "la siembra tiene que caber bajo el tope que read_checkpoint comprueba antes"
    with pytest.raises(RecursionError):
        json.loads(payload)

    path = tmp_path / "journal.checkpoint"
    path.write_bytes(payload)
    reading = read_checkpoint(path, _keyring(), INSTANCE)
    assert reading.state is CheckpointState.UNVERIFIABLE
    assert reading.reason is UnverifiableReason.UNREADABLE


# --- apartado de un checkpoint inverificable ---


def _rewrite(path: Path, generation: int = 46, sha256: str = "b" * 64) -> None:
    write_checkpoint(
        path, _keyring(), generation, sha256, INSTANCE, sha256_at_generation=lambda g: OWNER_SHA, contrasted_after=0
    )


def _rejected(tmp_path: Path) -> list[Path]:
    return sorted(tmp_path.glob("journal.checkpoint.rejected-*"))


def test_invalid_mac_checkpoint_is_set_aside_and_replaced(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = _written(tmp_path)
    _tampered(path, last_generation=999)
    tampered_bytes = path.read_bytes()
    with caplog.at_level("ERROR"):
        _rewrite(path)
    assert [item.read_bytes() for item in _rejected(tmp_path)] == [tampered_bytes]
    assert read_checkpoint(path, _keyring(), INSTANCE).generation == 46
    assert "reason=invalid_mac" in caplog.text


def test_absent_checkpoint_sets_nothing_aside(tmp_path: Path) -> None:
    path = tmp_path / "journal.checkpoint"
    _rewrite(path)
    assert _rejected(tmp_path) == []
    assert read_checkpoint(path, _keyring(), INSTANCE).generation == 46


def test_write_checkpoint_refuses_generation_zero_and_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "journal.checkpoint"
    with pytest.raises(ValueError, match="nunca atestigua un diario vacio"):
        write_checkpoint(
            path, _keyring(), 0, GENESIS_PREV, INSTANCE, sha256_at_generation=lambda g: None, contrasted_after=0
        )
    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


def test_usable_up_to_date_checkpoint_is_untouched(tmp_path: Path) -> None:
    path = _written(tmp_path)
    before = path.read_bytes()
    write_checkpoint(
        path, _keyring(), 45, OWNER_SHA, INSTANCE, sha256_at_generation=lambda g: OWNER_SHA, contrasted_after=0
    )
    assert path.read_bytes() == before
    assert _rejected(tmp_path) == []


def test_repeated_flushes_do_not_accumulate_set_aside_files(tmp_path: Path) -> None:
    path = _written(tmp_path)
    _tampered(path, last_generation=999)
    for generation in (46, 47, 48):
        _rewrite(path, generation=generation, sha256=OWNER_SHA)
    assert len(_rejected(tmp_path)) == 1
    assert read_checkpoint(path, _keyring(), INSTANCE).generation == 48


def test_failed_set_aside_still_replaces_and_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _written(tmp_path)
    _tampered(path, last_generation=999)
    real_replace = os.replace

    def failing_for_rejected(source: object, destination: object) -> None:
        if ".rejected-" in str(destination):
            raise PermissionError("denied")
        real_replace(source, destination)

    monkeypatch.setattr(os, "replace", failing_for_rejected)
    with caplog.at_level("ERROR"):
        _rewrite(path)
    assert "checkpoint_unverifiable_not_preserved" in caplog.text
    assert _rejected(tmp_path) == []
    assert read_checkpoint(path, _keyring(), INSTANCE).generation == 46
