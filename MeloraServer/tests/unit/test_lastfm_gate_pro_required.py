"""El estado "Last.fm exige Pro" en la puerta, sin red ni base de datos.

El SQL (`RETURNING`, la transición única, la cola) lo prueba `tests/integration/test_lastfm_gate_pro_required.py`.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest

from melora.lastfm.gate import GateState, LastFmGate, StopReason

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


class FakeProStore:
    """Misma semántica de transición que `PostgresGateStore`."""

    def __init__(self) -> None:
        self.since: datetime | None = None
        self.due: datetime | None = None
        self.waits: list[float] = []
        self.reconcile: datetime | None = None

    async def record_pro_required(self, cadence_seconds: float) -> bool:
        if self.since is not None:
            return False
        self.since, self.due = NOW, NOW
        self.waits.append(cadence_seconds)
        return True

    async def reserve_pro_probe(self, cadence_seconds: float) -> bool:
        if self.since is None:
            return False
        self.waits.append(cadence_seconds)
        return True

    async def clear_pro_required(self) -> bool:
        if self.since is None:
            return False
        self.since = self.due = None
        self.reconcile = NOW
        return True


def make_gate(jitter: float = 0.0) -> tuple[LastFmGate, FakeProStore]:
    store = FakeProStore()
    gate = LastFmGate(store, base_seconds=60.0, max_seconds=3600.0, jitter=lambda: jitter)  # type: ignore[arg-type]
    return gate, store


def state(**columns) -> GateState:
    return GateState(None, None, 0, **columns)


def test_reads_allowed_es_falso_con_pro_required() -> None:
    assert state().reads_allowed is True
    assert state(pro_required_since=NOW).pro_required is True
    assert state(pro_required_since=NOW).reads_allowed is False


def test_el_scrobbling_y_el_now_playing_siguen_con_pro_required() -> None:
    pro = state(pro_required_since=NOW, pro_probe_due_at=NOW)
    assert pro.worker_sends_allowed is True
    assert pro.now_playing_allowed is True
    assert pro.auth_allowed is True
    assert pro.is_stopped is False
    assert pro.breaker_open is False


def test_pro_required_no_enmascara_una_parada() -> None:
    stopped = GateState(StopReason.SUSPENDED, None, 0, pro_required_since=NOW, pro_probe_due_at=NOW)
    assert stopped.is_stopped is True
    assert stopped.worker_sends_allowed is False


@pytest.mark.asyncio
async def test_solo_la_primera_transicion_registra_y_escribe_el_log(caplog: pytest.LogCaptureFixture) -> None:
    gate, _ = make_gate()
    with caplog.at_level(logging.WARNING, logger="melora.lastfm.gate"):
        first = await gate.record_pro_required()
        second = await gate.record_pro_required()
    assert (first, second) == (True, False)
    detected = [r for r in caplog.records if r.getMessage() == "lastfm.pro_required.detected"]
    assert len(detected) == 1


@pytest.mark.asyncio
async def test_la_cadencia_de_la_sonda_son_seis_horas_con_jitter() -> None:
    gate, store = make_gate(jitter=0.2)
    await gate.record_pro_required()
    assert store.waits == [pytest.approx(6 * 3600 * 1.2)]
    assert await gate.reserve_pro_probe() is True


@pytest.mark.asyncio
async def test_sin_aviso_no_hay_sonda_ni_limpieza(caplog: pytest.LogCaptureFixture) -> None:
    gate, store = make_gate()
    with caplog.at_level(logging.WARNING, logger="melora.lastfm.gate"):
        assert await gate.reserve_pro_probe() is False
        assert await gate.clear_pro_required() is False
    assert store.reconcile is None
    assert not [r for r in caplog.records if "pro_required" in r.getMessage()]


@pytest.mark.asyncio
async def test_limpiar_pide_la_reconciliacion_y_escribe_el_log_una_vez(caplog: pytest.LogCaptureFixture) -> None:
    gate, store = make_gate()
    await gate.record_pro_required()
    with caplog.at_level(logging.WARNING, logger="melora.lastfm.gate"):
        assert await gate.clear_pro_required() is True
        assert await gate.clear_pro_required() is False
    assert store.reconcile == NOW
    cleared = [r for r in caplog.records if r.getMessage() == "lastfm.pro_required.cleared"]
    assert len(cleared) == 1
