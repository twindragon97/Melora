"""`SignalReader` con la clave de la instancia sin Pro: no lee, sondea una vez por vencimiento y registra el 33."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from melora.lastfm.gate import GateState
from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind
from melora.worker.signal_reader import SignalReader
from tests.unit.test_signal_reader import NOW, FakeClient, FakeGate, FakePacer, FakeSignals, FakeTurns, _due

PRO_REQUIRED_STATE = GateState(None, None, 0, pro_required_since=NOW, pro_probe_due_at=NOW)


class ProGate(FakeGate):
    def __init__(self, state: GateState, *, probe_due: bool) -> None:
        super().__init__(state)
        self.probe_due = probe_due
        self.reservations = 0
        self.cleared = 0
        self.pro_required_records = 0

    async def reserve_pro_probe(self) -> bool:
        self.reservations += 1
        return self.probe_due

    async def clear_pro_required(self) -> bool:
        self.cleared += 1
        return True

    async def record_pro_required(self) -> bool:
        self.pro_required_records += 1
        return True


class ExclusivePacer(FakePacer):
    @asynccontextmanager
    async def exclusive(self):  # noqa: ANN201
        self.inside = True
        try:
            yield True
        finally:
            self.inside = False


def _build(
    gate: ProGate, *, outcome=None, due=("recent",)  # noqa: ANN001
) -> tuple[SignalReader, FakeTurns, ExclusivePacer, FakeClient]:
    turns = FakeTurns([_due(signal) for signal in due])
    signals = FakeSignals(turns)
    pacer = ExclusivePacer()
    client = FakeClient(pacer, outcome)
    reader = SignalReader(
        turns,  # type: ignore[arg-type]
        signals,  # type: ignore[arg-type]
        gate,  # type: ignore[arg-type]
        pacer,  # type: ignore[arg-type]
        client,
        calls_per_turn=5,
        idle_seconds=5,
        clock=lambda: NOW,
        jitter=lambda: 0.0,
    )
    return reader, turns, pacer, client


def test_con_pro_requerido_el_lector_no_reclama_turnos() -> None:
    gate = ProGate(PRO_REQUIRED_STATE, probe_due=False)
    reader, turns, pacer, client = _build(gate)
    assert asyncio.run(reader.run_turn()) is False
    assert (turns.claims, pacer.priorities, client.calls) == (0, [], [])


def test_la_sonda_no_se_lanza_si_no_esta_vencida() -> None:
    gate = ProGate(PRO_REQUIRED_STATE, probe_due=False)
    reader, _, _, client = _build(gate)
    asyncio.run(reader.run_turn())
    assert (gate.reservations, client.calls, gate.cleared) == (1, [], 0)


def test_la_sonda_vencida_lee_un_artista_fijo_bajo_el_cerrojo_y_un_200_limpia_la_puerta() -> None:
    gate = ProGate(PRO_REQUIRED_STATE, probe_due=True)
    reader, turns, _, client = _build(gate, outcome={"toptags": {"tag": []}})
    assert asyncio.run(reader.run_turn()) is False
    assert client.calls == [("artist.getTopTags", {"artist": "The Beatles"})]
    assert client.had_permit == [True]
    assert (gate.cleared, turns.claims) == (1, 0)


class UnlockedPacer(ExclusivePacer):
    @asynccontextmanager
    async def exclusive(self):  # noqa: ANN201
        yield False


def test_sin_cerrojo_la_sonda_no_gasta_la_reserva() -> None:
    gate = ProGate(PRO_REQUIRED_STATE, probe_due=True)
    reader, _, _, client = _build(gate)
    reader._pacer = UnlockedPacer()  # type: ignore[attr-defined]
    asyncio.run(reader.run_turn())
    assert (gate.reservations, client.calls, gate.cleared) == (0, [], 0)


def test_un_33_en_la_sonda_no_cambia_nada() -> None:
    error = LastFmReadError(LastFmReadErrorKind.PRO_REQUIRED, "artist.getTopTags", 33)
    gate = ProGate(PRO_REQUIRED_STATE, probe_due=True)
    reader, _, _, client = _build(gate, outcome=error)
    asyncio.run(reader.run_turn())
    assert len(client.calls) == 1
    assert (gate.cleared, gate.failures, gate.pro_required_records) == (0, [], 0)


def test_un_29_en_la_sonda_va_a_la_puerta() -> None:
    error = LastFmReadError(LastFmReadErrorKind.RATE_LIMITED, "artist.getTopTags", 29)
    gate = ProGate(PRO_REQUIRED_STATE, probe_due=True)
    reader, _, _, _ = _build(gate, outcome=error)
    asyncio.run(reader.run_turn())
    assert ([failure.error_code for failure in gate.failures], gate.cleared) == ([29], 0)


def test_una_lectura_con_33_registra_pro_required_y_no_cuenta_fallo() -> None:
    error = LastFmReadError(LastFmReadErrorKind.PRO_REQUIRED, "user.getRecentTracks", 33)
    gate = ProGate(GateState(None, None, 0), probe_due=False)
    reader, _, _, client = _build(gate, outcome=error, due=("recent", "top_artists_1month"))
    turns_signals = reader._signals
    assert asyncio.run(reader.run_turn()) is True
    assert len(client.calls) == 1  # el 33 acaba el turno
    assert (gate.pro_required_records, gate.failures) == (1, [])
    name, args, kwargs = turns_signals.calls[0]  # type: ignore[attr-defined]
    assert (name, args) == ("record_failure", ("recent", "transient"))
    assert kwargs["counts_as_failure"] is False
