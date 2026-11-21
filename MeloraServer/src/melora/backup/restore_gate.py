"""Compuerta de restauración (ADR-0004 §8.3): qué señales indican una reconciliación pendiente.

Sólo evalúa; no decide qué hacer. La decisión (fallar el arranque hoy, reconciliar cuando
exista) es del llamador. Evalúa S1, S2, S3 y S5.

S4 (diario ausente, ajeno o corrupto con el espejo ya inicializado) **no** está aquí a
propósito: `prepare_security_journal` la cubre antes de que esta compuerta corra, y
duplicarla daría dos criterios para lo mismo.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.tombstone import read_tombstone_key_versions_on
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.platform.errors import ConfigurationError
from melora.platform.keyring import Keyring
from melora.platform.security_journal.startup import read_mirror_state_on
from melora.platform.security_journal.writer import journal_path, read_journal_tail

_PENDING_RECONCILIATION_STATES = frozenset({"pending", "running", "failed"})
_READ_RECONCILIATION_STATE_SQL = text("SELECT state FROM restore_reconciliation WHERE id = 1")


class RestoreSignal(StrEnum):
    S1_MARKER = "S1"
    S2_DATABASE_BEHIND_JOURNAL = "S2"
    S3_RECONCILIATION_UNFINISHED = "S3"
    S5_MISSING_KEY_VERSION = "S5"


class RestoreGateStatus(StrEnum):
    OPEN = "open"
    RECONCILIATION_PENDING = "reconciliation_pending"
    CLOSED_FAILURE = "closed_failure"


@dataclass(frozen=True, slots=True)
class RestoreGateReadings:
    """Las cuatro lecturas de las que depende la evaluación."""

    marker_present: bool
    mirror_generation: int
    journal_last_generation: int
    reconciliation_state: str
    tombstone_key_versions: frozenset[int]
    keyring_versions: frozenset[int]


@dataclass(frozen=True, slots=True)
class RestoreGateResult:
    status: RestoreGateStatus
    signals: tuple[RestoreSignal, ...]

    @property
    def is_open(self) -> bool:
        return self.status is RestoreGateStatus.OPEN


def evaluate_restore_gate_readings(readings: RestoreGateReadings) -> RestoreGateResult:
    signals: list[RestoreSignal] = []
    if readings.marker_present:
        signals.append(RestoreSignal.S1_MARKER)
    # `>` no es S2: el espejo por delante del fichero es la ventana normal de §8.2.
    if readings.mirror_generation < readings.journal_last_generation:
        signals.append(RestoreSignal.S2_DATABASE_BEHIND_JOURNAL)
    if readings.reconciliation_state in _PENDING_RECONCILIATION_STATES:
        signals.append(RestoreSignal.S3_RECONCILIATION_UNFINISHED)

    if not signals:
        return RestoreGateResult(RestoreGateStatus.OPEN, ())

    # S5 sólo cuenta con reconciliación pendiente (§8.3), y entonces es fallo cerrado.
    if readings.tombstone_key_versions - readings.keyring_versions:
        signals.append(RestoreSignal.S5_MISSING_KEY_VERSION)
        return RestoreGateResult(RestoreGateStatus.CLOSED_FAILURE, tuple(signals))
    return RestoreGateResult(RestoreGateStatus.RECONCILIATION_PENDING, tuple(signals))


async def read_restore_gate_readings(
    connection: AsyncConnection, *, instance_directory: Path, keyring: Keyring
) -> RestoreGateReadings:
    marker_present = (instance_directory / RESTORE_MARKER_NAME).exists()
    mirror = await read_mirror_state_on(connection)
    state = (await connection.execute(_READ_RECONCILIATION_STATE_SQL)).scalar_one()
    tombstone_versions = await read_tombstone_key_versions_on(connection)
    # Un fichero ausente cuenta como cola 0: si el espejo ya había anexado algo, S4 lo rechazó antes.
    try:
        journal_tail = await asyncio.to_thread(read_journal_tail, journal_path(instance_directory))
        journal_last_generation = journal_tail.last_generation
    except FileNotFoundError:
        journal_last_generation = 0
    return RestoreGateReadings(
        marker_present=marker_present,
        mirror_generation=mirror.generation,
        journal_last_generation=journal_last_generation,
        reconciliation_state=str(state),
        tombstone_key_versions=tombstone_versions,
        keyring_versions=keyring.versions,
    )


class RestoreGateClosed(ConfigurationError):
    """La compuerta no está abierta y no hay reconciliación que la abra. Sin datos de usuario."""


def refusal_message(result: RestoreGateResult) -> str:
    signals = ", ".join(signal.value for signal in result.signals)
    kind = (
        "fallo cerrado (falta una version de clave del llavero)"
        if result.status is RestoreGateStatus.CLOSED_FAILURE
        else "reconciliacion de restauracion pendiente"
    )
    return (
        f"compuerta de restauracion cerrada: {kind}; senales activas: {signals}. "
        "La reconciliacion llegara en M25; hasta entonces `api` no sirve."
    )


async def evaluate_restore_gate(
    connection: AsyncConnection, *, instance_directory: Path, keyring: Keyring
) -> RestoreGateResult:
    readings = await read_restore_gate_readings(
        connection, instance_directory=instance_directory, keyring=keyring
    )
    return evaluate_restore_gate_readings(readings)
