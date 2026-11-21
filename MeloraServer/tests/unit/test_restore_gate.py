"""Evaluación de la compuerta de restauración (ADR-0004 §8.3): S1, S2, S3 y S5."""

from __future__ import annotations

import pytest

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
