"""Evaluación de la compuerta de restauración (ADR-0004 §8.3): S1, S2, S3 y S5."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from melora.backup import restore_gate
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.backup.restore_gate import (
    RestoreGateReadings,
    RestoreGateStatus,
    RestoreSignal,
    evaluate_restore_gate_readings,
    refusal_message,
)


def _readings(**changes: object) -> RestoreGateReadings:
    base = {
        "marker_present": False,
        "mirror_generation": 5,
        "journal_last_generation": 5,
        "reconciliation_state": "idle",
        "tombstone_key_versions": frozenset({1}),
        "keyring_versions": frozenset({1}),
    }
    base.update(changes)
    return RestoreGateReadings(**base)  # type: ignore[arg-type]


class _FakeResult:
    def scalar_one(self) -> str:
        return "idle"


class _FakeConnection:
    async def execute(self, _statement: object) -> _FakeResult:
        return _FakeResult()


async def _zero(_connection: object) -> int:
    return 0


def _dangling_marker(instance: Path) -> None:
    try:
        (instance / RESTORE_MARKER_NAME).symlink_to(instance / "no-existe")
    except OSError as error:
        pytest.skip(f"no se pueden crear enlaces simbolicos aqui: {error}")


async def test_worker_gate_reads_a_dangling_symlink_marker_as_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dangling_marker(tmp_path)
    monkeypatch.setattr(restore_gate, "read_journal_generation", _zero)

    result = await restore_gate.evaluate_worker_restore_gate(_FakeConnection(), instance_directory=tmp_path)  # type: ignore[arg-type]

    assert RestoreSignal.S1_MARKER in result.signals


async def test_api_gate_reads_a_dangling_symlink_marker_as_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dangling_marker(tmp_path)

    class _Mirror:
        generation = 0

    async def mirror(_connection: object) -> _Mirror:
        return _Mirror()

    async def no_versions(_connection: object) -> frozenset[int]:
        return frozenset()

    monkeypatch.setattr(restore_gate, "read_mirror_state_on", mirror)
    monkeypatch.setattr(restore_gate, "read_tombstone_key_versions_on", no_versions)
    keyring = SimpleNamespace(versions=frozenset())

    readings = await restore_gate.read_restore_gate_readings(
        _FakeConnection(),  # type: ignore[arg-type]
        instance_directory=tmp_path,
        keyring=keyring,  # type: ignore[arg-type]
    )

    assert readings.marker_present is True


@pytest.fixture
def undeterminable_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    """El EACCES real no se reproduce en este Windows: se simula haciendo que `lstat` falle solo para el marcador.
    En Linux (produccion) `os.path.lexists` pasaria por ese `lstat` y devolveria False: las pruebas se pondrian rojas."""
    real_lstat = os.lstat

    def lstat_refusing_the_marker(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path).name == RESTORE_MARKER_NAME:
            raise PermissionError(13, "denegado")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat_refusing_the_marker)


async def test_worker_gate_treats_an_undeterminable_marker_as_present_and_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    undeterminable_marker: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(restore_gate, "read_journal_generation", _zero)

    with caplog.at_level("ERROR"):
        result = await restore_gate.evaluate_worker_restore_gate(_FakeConnection(), instance_directory=tmp_path)  # type: ignore[arg-type]

    assert result.signals == (RestoreSignal.S1_MARKER_UNVERIFIABLE,)
    assert not result.is_open
    assert "No se pudo comprobar `restore-pending`" in caplog.text
    assert str(tmp_path) not in caplog.text


async def test_api_gate_treats_an_undeterminable_marker_as_present_and_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    undeterminable_marker: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _Mirror:
        generation = 0

    async def mirror(_connection: object) -> _Mirror:
        return _Mirror()

    async def no_versions(_connection: object) -> frozenset[int]:
        return frozenset()

    monkeypatch.setattr(restore_gate, "read_mirror_state_on", mirror)
    monkeypatch.setattr(restore_gate, "read_tombstone_key_versions_on", no_versions)

    with caplog.at_level("ERROR"):
        readings = await restore_gate.read_restore_gate_readings(
            _FakeConnection(),  # type: ignore[arg-type]
            instance_directory=tmp_path,
            keyring=SimpleNamespace(versions=frozenset()),  # type: ignore[arg-type]
        )

    assert readings.marker_unverifiable is True
    assert readings.marker_present is False
    assert evaluate_restore_gate_readings(readings).signals == (RestoreSignal.S1_MARKER_UNVERIFIABLE,)
    assert "No se pudo comprobar `restore-pending`" in caplog.text
    assert str(tmp_path) not in caplog.text


def test_an_unverifiable_marker_closes_the_gate_and_the_message_names_the_real_cause():
    result = evaluate_restore_gate_readings(_readings(marker_unverifiable=True))

    assert not result.is_open
    assert result.status is RestoreGateStatus.CLOSED_FAILURE
    message = refusal_message(result)
    assert "reconciliacion de restauracion pendiente" not in message
    assert "version de clave" not in message
    assert "volumen de instancia" in message
    assert "permisos" in message
    assert "S1_UNVERIFIABLE" in message


def test_an_unverifiable_marker_with_another_signal_names_both_causes():
    result = evaluate_restore_gate_readings(_readings(marker_unverifiable=True, reconciliation_state="failed"))

    assert result.status is RestoreGateStatus.CLOSED_FAILURE
    message = refusal_message(result)
    assert "volumen de instancia" in message
    assert "reconciliacion de restauracion pendiente" in message
    assert "version de clave" not in message


def test_ninguna_senal_deja_la_compuerta_abierta():
    result = evaluate_restore_gate_readings(_readings())
    assert result.status is RestoreGateStatus.OPEN
    assert result.signals == ()
    assert result.is_open


def test_solo_el_marcador_es_s1():
    result = evaluate_restore_gate_readings(_readings(marker_present=True))
    assert result.status is RestoreGateStatus.RECONCILIATION_PENDING
    assert result.signals == (RestoreSignal.S1_MARKER,)


def test_espejo_por_detras_del_diario_es_s2():
    result = evaluate_restore_gate_readings(_readings(mirror_generation=4, journal_last_generation=5))
    assert result.status is RestoreGateStatus.RECONCILIATION_PENDING
    assert result.signals == (RestoreSignal.S2_DATABASE_BEHIND_JOURNAL,)


def test_espejo_por_delante_del_diario_no_es_s2():
    result = evaluate_restore_gate_readings(_readings(mirror_generation=6, journal_last_generation=5))
    assert result.is_open


@pytest.mark.parametrize("state", ["pending", "running", "failed"])
def test_los_estados_inacabados_son_s3(state: str):
    result = evaluate_restore_gate_readings(_readings(reconciliation_state=state))
    assert result.status is RestoreGateStatus.RECONCILIATION_PENDING
    assert result.signals == (RestoreSignal.S3_RECONCILIATION_UNFINISHED,)


def test_idle_no_activa_s3():
    assert evaluate_restore_gate_readings(_readings(reconciliation_state="idle")).is_open


def test_s5_con_pendiente_es_fallo_cerrado():
    result = evaluate_restore_gate_readings(
        _readings(marker_present=True, tombstone_key_versions=frozenset({1, 2}))
    )
    assert result.status is RestoreGateStatus.CLOSED_FAILURE
    assert result.signals == (RestoreSignal.S1_MARKER, RestoreSignal.S5_MISSING_KEY_VERSION)


def test_sin_pendiente_una_version_ausente_no_cierra_nada():
    result = evaluate_restore_gate_readings(_readings(tombstone_key_versions=frozenset({1, 2})))
    assert result.is_open
    assert result.signals == ()


def test_el_mensaje_nombra_las_senales_y_que_api_no_sirve():
    result = evaluate_restore_gate_readings(_readings(marker_present=True, reconciliation_state="failed"))
    message = refusal_message(result)
    assert "S1" in message and "S3" in message
    assert "`api` no sirve" in message
