"""Compuerta de restauración (ADR-0004 §8.3): qué señales indican una reconciliación pendiente.

Sólo evalúa; no decide qué hacer. La decisión (fallar el arranque hoy, reconciliar cuando
exista) es del llamador. Evalúa S1, S2, S3 y S5.

S4 (diario ausente, ajeno o corrupto con el espejo ya inicializado) **no** está aquí a
propósito: `verify_security_journal` la cubre antes de que esta compuerta corra, y
duplicarla daría dos criterios para lo mismo.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.tombstone import read_tombstone_key_versions_on
from melora.backup.restore_plan import RESTORE_MARKER_NAME
from melora.platform.errors import ConfigurationError
from melora.platform.keyring import Keyring
from melora.platform.safe_read import path_presence
from melora.platform.security_journal.reconcile import read_journal_generation
from melora.platform.security_journal.startup import read_mirror_state_on
from melora.platform.security_journal.writer import journal_path, read_journal_tail

logger = logging.getLogger(__name__)

_PENDING_RECONCILIATION_STATES = frozenset({"pending", "running", "failed"})
_READ_RECONCILIATION_STATE_SQL = text("SELECT state FROM restore_reconciliation WHERE id = 1")


class RestoreSignal(StrEnum):
    S1_MARKER = "S1"
    # No es una restauracion: no se pudo ni comprobar el marcador. Tiene nombre propio para que el operador no
    # busque una restauracion que no ocurrio cuando lo que hay que arreglar son los permisos del volumen.
    S1_MARKER_UNVERIFIABLE = "S1_UNVERIFIABLE"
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
    # `True` si no se pudo determinar si `restore-pending` existe. Cierra la compuerta igual que S1 (falla cerrada),
    # pero se cuenta aparte para que el mensaje diga la causa real. `marker_present` es entonces `False`.
    marker_unverifiable: bool = False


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
    if readings.marker_unverifiable:
        signals.append(RestoreSignal.S1_MARKER_UNVERIFIABLE)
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
    # Con el volumen ilegible ninguna reconciliacion puede arreglar nada (no es un estado de la base) y en cambio
    # mutaria la base y auditaria en cada arranque. Es fallo cerrado, no reconciliacion pendiente: el arranque
    # no debe llamar a `run_reconciliation`. Tampoco con S2/S3 a la vez: sin poder leer el marcador no se sabe.
    if readings.marker_unverifiable:
        return RestoreGateResult(RestoreGateStatus.CLOSED_FAILURE, tuple(signals))
    return RestoreGateResult(RestoreGateStatus.RECONCILIATION_PENDING, tuple(signals))


def _read_marker(instance_directory: Path) -> tuple[bool, bool]:
    """S1: devuelve `(marker_present, marker_unverifiable)`. Es una compuerta de seguridad y falla CERRADA: si no se
    puede determinar si `restore-pending` existe (EACCES en el directorio de instancia, montaje a medias) la
    compuerta se cierra con la senal propia `S1_MARKER_UNVERIFIABLE`. `os.path.lexists` devolvia `False` ante
    cualquier `OSError` y habria abierto la compuerta sobre una base a medio restaurar."""
    presence = path_presence(instance_directory / RESTORE_MARKER_NAME)
    if presence is None:
        logger.error("No se pudo comprobar `restore-pending`: la compuerta de restauracion se trata como cerrada")
        return False, True
    return presence, False


async def read_restore_gate_readings(
    connection: AsyncConnection, *, instance_directory: Path, keyring: Keyring
) -> RestoreGateReadings:
    marker_present, marker_unverifiable = _read_marker(instance_directory)
    mirror = await read_mirror_state_on(connection)
    state = (await connection.execute(_READ_RECONCILIATION_STATE_SQL)).scalar_one()
    tombstone_versions = await read_tombstone_key_versions_on(connection)
    return RestoreGateReadings(
        marker_present=marker_present,
        marker_unverifiable=marker_unverifiable,
        mirror_generation=mirror.generation,
        journal_last_generation=await _read_journal_last_generation(instance_directory),
        reconciliation_state=str(state),
        tombstone_key_versions=tombstone_versions,
        keyring_versions=keyring.versions,
    )


async def _read_journal_last_generation(instance_directory: Path) -> int:
    # Un fichero ausente cuenta como cola 0: si el espejo ya había anexado algo, S4 lo rechazó antes.
    try:
        journal_tail = await asyncio.to_thread(read_journal_tail, journal_path(instance_directory))
    except FileNotFoundError:
        return 0
    return journal_tail.last_generation


async def evaluate_worker_restore_gate(
    connection: AsyncConnection, *, instance_directory: Path
) -> RestoreGateResult:
    """La compuerta tal como la ve el worker (ADR-0010 3.3.2): sólo S1, S2 y S3, en solo lectura.

    S4 y S5 no son del worker, y no es un descuido: S5 necesita las versiones de clave de los
    tombstones y el llavero, y el worker no tiene `k_tombstone` (ADR-0010 2.3); S4 ya impide que
    `api` abra la compuerta (3.3.3). Con S1, S2 o S3 el resultado es el mismo que daría `api`,
    porque la decisión sigue siendo `evaluate_restore_gate_readings`: las dos lecturas que el worker
    no hace se pasan vacías, y con ellas S5 no puede añadirse. Sólo importa si la compuerta está
    abierta, no cuál de los dos cierres es.
    """
    marker_present, marker_unverifiable = _read_marker(instance_directory)
    readings = RestoreGateReadings(
        marker_present=marker_present,
        marker_unverifiable=marker_unverifiable,
        mirror_generation=await read_journal_generation(connection),
        journal_last_generation=await _read_journal_last_generation(instance_directory),
        reconciliation_state=str((await connection.execute(_READ_RECONCILIATION_STATE_SQL)).scalar_one()),
        tombstone_key_versions=frozenset(),
        keyring_versions=frozenset(),
    )
    return evaluate_restore_gate_readings(readings)


class RestoreGateClosed(ConfigurationError):
    """La compuerta no está abierta y no hay reconciliación que la abra. Sin datos de usuario."""


def refusal_message(result: RestoreGateResult) -> str:
    signals = ", ".join(signal.value for signal in result.signals)
    causes: list[str] = []
    if RestoreSignal.S1_MARKER_UNVERIFIABLE in result.signals:
        causes.append(
            "no se pudo comprobar si existe el marcador `restore-pending` en el volumen de instancia: "
            "revisa los permisos y el montaje de ese volumen (puede que no haya ninguna restauracion pendiente)"
        )
    if any(signal is not RestoreSignal.S1_MARKER_UNVERIFIABLE for signal in result.signals):
        causes.append(
            "fallo cerrado (falta una version de clave del llavero)"
            if RestoreSignal.S5_MISSING_KEY_VERSION in result.signals
            else "reconciliacion de restauracion pendiente"
        )
    kind = "; ".join(causes)
    return (
        f"compuerta de restauracion cerrada: {kind}; senales activas: {signals}. "
        "`api` no sirve hasta que la compuerta este abierta."
    )


async def evaluate_restore_gate(
    connection: AsyncConnection, *, instance_directory: Path, keyring: Keyring
) -> RestoreGateResult:
    readings = await read_restore_gate_readings(
        connection, instance_directory=instance_directory, keyring=keyring
    )
    return evaluate_restore_gate_readings(readings)
