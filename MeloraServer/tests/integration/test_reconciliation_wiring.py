"""Con que rol corre cada cosa en `_require_open_restore_gate` (M25 P4, ADR-0004 §8.4).

La reconciliacion corre como `melora_owner` y la compuerta se evalua como `melora_app`. Se comprueba por el
rol efectivo de la conexion que recibe cada funcion, no por la fabrica que se llamo: una prueba de fabrica
seguiria verde si manana la fabrica devolviera el motor equivocado.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.reconciliation_run import ReconciliationOutcome
from melora.backup.restore_gate import RestoreGateResult, RestoreGateStatus, RestoreSignal
from melora.entrypoints import api_entrypoint
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio


async def _role_of(engine: AsyncEngine) -> tuple[str, str]:
    async with engine.connect() as connection:
        row = (await connection.execute(text("SELECT current_database(), session_user"))).one()
    return row[0], row[1]


async def test_the_reconciliation_runs_as_owner_and_the_gate_is_evaluated_as_app(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate_roles: list[tuple[str, str]] = []
    reconciliation_roles: list[tuple[str, str]] = []
    pending = RestoreGateResult(RestoreGateStatus.RECONCILIATION_PENDING, (RestoreSignal.S1_MARKER,))
    open_gate = RestoreGateResult(RestoreGateStatus.OPEN, ())

    async def evaluate(engine, keyring):
        gate_roles.append(await _role_of(engine))
        return pending if len(gate_roles) == 1 else open_gate

    async def reconcile(engine, keyring, *, instance_directory, checkpoint_file):
        reconciliation_roles.append(await _role_of(engine))
        return ReconciliationOutcome(completed=True)

    monkeypatch.setattr(api_entrypoint, "_evaluate_gate", evaluate)
    monkeypatch.setattr(api_entrypoint, "run_reconciliation", reconcile)

    await api_entrypoint._require_open_restore_gate(test_db_env, object())  # type: ignore[arg-type]

    assert reconciliation_roles == [("melora_ci", "melora_owner")]
    assert gate_roles == [("melora_ci", "melora_app"), ("melora_ci", "melora_app")]
