"""Reclamación de la reconciliación de restauración (ADR-0004 §8.4, paso 0).

Sólo la ficha de exclusión y la máquina de estados de la fila única `restore_reconciliation`;
ningún paso de la reconciliación vive aquí.

Los plazos se miden con el reloj de la base (`now()`), no con el del proceso: dos réplicas con
relojes distintos no deben discrepar sobre si un *lease* caducó.
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.backup.errors import BackupError
from melora.backup.restore_gate import evaluate_restore_gate
from melora.platform.keyring import Keyring

DEFAULT_LEASE_SECONDS = 60.0
# Un tercio del lease: tolera dos latidos perdidos antes de que otra réplica retome.
DEFAULT_HEARTBEAT_PERIOD_SECONDS = 20.0

# Misma forma que `ck_restore_reconciliation_error_code_shape` (migración 0077).
ERROR_CODE_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,63}")

# Una sola forma de preguntar si el lease vive: la comparten el reclamo y la ficha de exclusión.
_LEASE_ALIVE_EXPRESSION = "coalesce(lease_expires_at > now(), false)"

_LOCK_ROW_SQL = text(
    f"SELECT state, claimed_by, {_LEASE_ALIVE_EXPRESSION} AS lease_alive "
    "FROM restore_reconciliation WHERE id = 1 FOR UPDATE"
)
_CLAIM_SQL = text(
    "UPDATE restore_reconciliation SET state = 'running', claimed_by = :claimant, "
    "lease_expires_at = now() + make_interval(secs => :lease_seconds), heartbeat_at = now(), "
    "failed_step = NULL, error_code = NULL WHERE id = 1"
)
_HEARTBEAT_SQL = text(
    "UPDATE restore_reconciliation SET "
    "lease_expires_at = now() + make_interval(secs => :lease_seconds), heartbeat_at = now() "
    f"WHERE id = 1 AND state = 'running' AND claimed_by = :claimant AND {_LEASE_ALIVE_EXPRESSION}"
)
_RELEASE_SQL = text(
    "UPDATE restore_reconciliation SET state = 'idle', last_reconciled_at = now(), "
    "claimed_by = NULL, lease_expires_at = NULL, heartbeat_at = NULL "
    "WHERE id = 1 AND state = 'running' AND claimed_by = :claimant"
)
_FAIL_SQL = text(
    "UPDATE restore_reconciliation SET state = 'failed', failed_step = :step, error_code = :code, "
    "claimed_by = NULL, lease_expires_at = NULL, heartbeat_at = NULL "
    "WHERE id = 1 AND state = 'running' AND claimed_by = :claimant"
)
_ASSERT_HELD_SQL = _LOCK_ROW_SQL


class ReconciliationClaimLost(BackupError):
    """El que escribe ya no es el reclamante: su lease caducó y otra réplica la retomó."""


@dataclass(frozen=True, slots=True)
class ClaimResult:
    claimed: bool
    # Quién la tiene cuando no es mía; nulo si la reclamé.
    held_by: str | None = None
    # No la reclamé porque, con la fila bloqueada, la compuerta ya estaba abierta: otra réplica
    # terminó. Distinto de `held_by`: aquello significa «espera», esto significa «sigue».
    not_needed: bool = False


def new_claimant_id() -> str:
    """Identificador de reclamante sin datos personales: pid y sufijo aleatorio.

    No lleva el nombre de la máquina: en un despliegue sin contenedor puede ser el de una persona.
    El sufijo evita que un `api` reiniciado con el mismo pid se confunda con su yo anterior.
    """
    return f"api-{os.getpid()}-{uuid.uuid4().hex[:8]}"


async def claim_reconciliation(
    engine: AsyncEngine,
    *,
    claimant: str,
    instance_directory: Path,
    keyring: Keyring,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
) -> ClaimResult:
    """Reclama la fila si está libre y si todavía hay motivo para reconciliar.

    Libre es: no `running`, o `running` con el lease caducado. Y el motivo se reevalúa AQUÍ, con la
    fila bloqueada, con la misma compuerta que decide el arranque (ADR-0004 §8.5: una sola forma de
    decidirlo). Sin eso, dos réplicas que vieron la compuerta cerrada reconciliarían una detrás de
    otra, y la segunda revocaría todas las sesiones de una instancia que ya sirve. Una base
    restaurada llega en `idle`, así que el estado de la fila no basta: lo que obliga son S1/S2, y
    un reclamante caducado (`running`/`failed`) sigue cerrando por S3, así que se retoma.
    """
    async with engine.begin() as connection:
        row = (await connection.execute(_LOCK_ROW_SQL)).one()
        if row.state == "running" and row.lease_alive:
            return ClaimResult(claimed=False, held_by=row.claimed_by)
        gate = await evaluate_restore_gate(
            connection, instance_directory=instance_directory, keyring=keyring
        )
        if gate.is_open:
            return ClaimResult(claimed=False, not_needed=True)
        await connection.execute(_CLAIM_SQL, {"claimant": claimant, "lease_seconds": lease_seconds})
    return ClaimResult(claimed=True)


async def assert_claim_held(connection: AsyncConnection, *, claimant: str) -> None:
    """Ficha de exclusión: bloquea la fila en la transacción del llamador y exige ser el reclamante.

    Exige además un lease vivo: un reclamante cuyo lease caducó se niega a escribir aunque nadie
    haya retomado todavía, porque su bucle de latido ha muerto y ya no hay garantía de exclusión.
    El bloqueo dura hasta el fin de esa transacción, así que nadie puede retomar la reclamación
    mientras el llamador escribe.
    """
    row = (await connection.execute(_ASSERT_HELD_SQL)).one()
    if row.state != "running" or row.claimed_by != claimant or not row.lease_alive:
        raise ReconciliationClaimLost("la reclamacion de la reconciliacion ya no es de este proceso")


async def heartbeat(
    engine: AsyncEngine, *, claimant: str, lease_seconds: float = DEFAULT_LEASE_SECONDS
) -> None:
    """Renueva el lease sólo si la ficha sigue siendo mía Y su lease vive; uno caducado no revive.

    Aunque nadie más haya reclamado, un lease caducado no se renueva: lanza `ReconciliationClaimLost`.
    """
    async with engine.begin() as connection:
        result = await connection.execute(
            _HEARTBEAT_SQL, {"claimant": claimant, "lease_seconds": lease_seconds}
        )
    if result.rowcount != 1:
        raise ReconciliationClaimLost("el latido llego tarde: otra replica retomo la reconciliacion")


async def mark_reconciled(connection: AsyncConnection, *, claimant: str) -> None:
    """Paso 8: `idle` con `last_reconciled_at`, y la reclamación liberada, en la transacción del llamador.

    La transacción es del llamador para que la auditoría del cierre y este marcado comiten juntos o no comiten.
    """
    result = await connection.execute(_RELEASE_SQL, {"claimant": claimant})
    if result.rowcount != 1:
        raise ReconciliationClaimLost("no se puede cerrar: la reclamacion ya no es de este proceso")


async def mark_failed(engine: AsyncEngine, *, claimant: str, step: int, error_code: str) -> None:
    """`failed` con el paso y un código cerrado; nunca el mensaje de una excepción."""
    if not ERROR_CODE_PATTERN.fullmatch(error_code):
        raise ValueError("error_code debe ser un codigo [a-z][a-z0-9_]{0,63}, no un mensaje")
    async with engine.begin() as connection:
        result = await connection.execute(
            _FAIL_SQL, {"claimant": claimant, "step": step, "code": error_code}
        )
    if result.rowcount != 1:
        raise ReconciliationClaimLost("no se puede marcar el fallo: la reclamacion ya no es de este proceso")
