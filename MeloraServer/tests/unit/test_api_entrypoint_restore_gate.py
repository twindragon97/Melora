"""El cableado de la compuerta de restauracion en el arranque de `api` (M25 P4).

`_require_open_restore_gate` decide si `api` sirve. Se parchean la evaluacion de la compuerta y
`run_reconciliation`; no se abre ninguna base.
"""

from __future__ import annotations

import pytest

from melora.backup.reconciliation_run import ReconciliationOutcome
from melora.backup.restore_gate import (
    RestoreGateClosed,
    RestoreGateReadings,
    RestoreGateResult,
    RestoreGateStatus,
    RestoreSignal,
    evaluate_restore_gate_readings,
)
from melora.entrypoints import api_entrypoint

pytestmark = pytest.mark.asyncio

_OPEN = RestoreGateResult(RestoreGateStatus.OPEN, ())
_PENDING = RestoreGateResult(RestoreGateStatus.RECONCILIATION_PENDING, (RestoreSignal.S1_MARKER,))
_S5 = RestoreGateResult(
    RestoreGateStatus.CLOSED_FAILURE, (RestoreSignal.S1_MARKER, RestoreSignal.S5_MISSING_KEY_VERSION)
)


class _Engine:
    async def dispose(self) -> None:
        return None


class _Wiring:
    def __init__(self, evaluations: list[RestoreGateResult], outcomes: list[ReconciliationOutcome]) -> None:
        self.evaluations = list(evaluations)
        self.outcomes = list(outcomes)
        self.evaluation_count = 0
        self.reconciliation_count = 0
        self.sleeps: list[float] = []


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch):
    def install(evaluations: list[RestoreGateResult], outcomes: list[ReconciliationOutcome] | None = None) -> _Wiring:
        state = _Wiring(evaluations, outcomes or [])

        async def evaluate(engine, keyring):
            state.evaluation_count += 1
            return state.evaluations.pop(0)

        async def reconcile(engine, keyring, *, instance_directory):
            state.reconciliation_count += 1
            return state.outcomes.pop(0)

        async def sleep(seconds: float) -> None:
            state.sleeps.append(seconds)

        monkeypatch.setattr(api_entrypoint, "create_app_engine", lambda settings: _Engine())
        monkeypatch.setattr(api_entrypoint, "create_reconciliation_engine", lambda settings: _Engine())
        monkeypatch.setattr(api_entrypoint, "_evaluate_gate", evaluate)
        monkeypatch.setattr(api_entrypoint, "run_reconciliation", reconcile)
        # La espera se inyecta parcheando `asyncio.sleep` del modulo: la firma de produccion no cambia.
        monkeypatch.setattr(api_entrypoint.asyncio, "sleep", sleep)
        return state

    return install


async def _require() -> None:
    await api_entrypoint._require_open_restore_gate(object(), object())  # type: ignore[arg-type]


async def test_an_open_gate_returns_without_reconciling(wire) -> None:
    state = wire([_OPEN])

    await _require()

    assert state.reconciliation_count == 0


async def test_pending_reconciles_once_then_reevaluates_and_returns_when_open(wire) -> None:
    state = wire([_PENDING, _OPEN], [ReconciliationOutcome(completed=True)])

    await _require()

    assert state.reconciliation_count == 1
    assert state.evaluation_count == 2


async def test_pending_reconciled_but_gate_still_closed_raises(wire) -> None:
    state = wire([_PENDING, _PENDING], [ReconciliationOutcome(completed=True)])

    with pytest.raises(RestoreGateClosed):
        await _require()

    assert state.reconciliation_count == 1
    assert state.evaluation_count == 2


async def test_s5_closed_failure_raises_without_reconciling(wire) -> None:
    state = wire([_S5])

    with pytest.raises(RestoreGateClosed):
        await _require()

    assert state.reconciliation_count == 0


async def test_an_unverifiable_marker_never_reconciles_and_the_gate_stays_closed(wire) -> None:
    """BLOQUEO M25: con el volumen ilegible `run_reconciliation` mutaba la base en cada reinicio."""
    # El resultado sale de la evaluacion real, no de una constante: lo que se prueba es el mapeo a estado.
    unverifiable = evaluate_restore_gate_readings(
        RestoreGateReadings(
            marker_present=False,
            marker_unverifiable=True,
            mirror_generation=0,
            journal_last_generation=0,
            reconciliation_state="idle",
            tombstone_key_versions=frozenset(),
            keyring_versions=frozenset(),
        )
    )
    state = wire([unverifiable], [ReconciliationOutcome(completed=True)])

    with pytest.raises(RestoreGateClosed) as closed:
        await _require()

    assert state.reconciliation_count == 0
    assert state.evaluation_count == 1
    assert "volumen de instancia" in str(closed.value)
    assert "permisos" in str(closed.value)


async def test_a_reconciliation_that_is_no_longer_needed_continues_without_waiting(wire) -> None:
    """«No la reclame porque ya no hace falta» es seguir, no esperar: otra replica cerro la compuerta."""
    state = wire([_PENDING, _OPEN], [ReconciliationOutcome(completed=False, not_needed=True)])

    await _require()

    assert state.reconciliation_count == 1
    assert state.evaluation_count == 2
    assert state.sleeps == []


async def test_a_claim_held_by_another_replica_waits_and_reevaluates_without_serving(wire) -> None:
    state = wire([_PENDING, _OPEN], [ReconciliationOutcome(completed=False, held_by="api-1-abcd")])

    await _require()

    assert state.reconciliation_count == 1
    assert state.evaluation_count == 2
    assert state.sleeps == [api_entrypoint.RECONCILIATION_WAIT_POLL_SECONDS]
