"""G-1 y G-2 de M22 §10: la puerta y el disyuntor, sin red ni base de datos.

La carrera real de dos sondas y el SQL (`RETURNING`, `GREATEST`) los prueba la integración; aquí
el predicado sin reloj, la tabla de resultados de la sonda y el reparto de paradas.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from melora.lastfm.gate import (
    GateState,
    LastFmGate,
    ProbeResult,
    StopReason,
    rate_limit_wait_seconds,
)
from melora.lastfm.link_service import LastFmInstanceRejectedError, LastFmLinkService
from melora.providers.lastfm_client import Delivery, LastFmError, LastFmErrorKind

NOW = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)
EXPIRED = NOW - timedelta(hours=5)
BASE, CAP = 60.0, 3600.0


class FakeGateStore:
    """Misma semántica que `PostgresGateStore`, con el reloj en `NOW`."""

    def __init__(self) -> None:
        self.stop_reason: StopReason | None = None
        self.until: datetime | None = None
        self.count = 0

    async def read_state(self) -> GateState:
        return GateState(self.stop_reason, self.until, self.count)

    async def record_stop(self, reason: StopReason) -> None:
        if self.stop_reason is not StopReason.SUSPENDED:
            self.stop_reason = reason

    async def record_rate_limit(self, wait_for: Callable[[int], float]) -> None:
        self.count += 1
        candidate = NOW + timedelta(seconds=wait_for(self.count))
        self.until = candidate if self.until is None else max(self.until, candidate)

    async def reserve_probe(self, wait_for: Callable[[int], float]) -> bool:
        if self.until is None or self.until > NOW:
            return False
        self.until = NOW + timedelta(seconds=wait_for(max(self.count, 1)))
        return True

    async def close_breaker(self) -> None:
        self.until, self.count = None, 0

    async def clear_stops(self, reasons: tuple[StopReason, ...]) -> bool:
        if self.stop_reason in reasons:
            self.stop_reason = None
            return True
        return False


def make_gate() -> tuple[LastFmGate, FakeGateStore]:
    store = FakeGateStore()
    return LastFmGate(store, base_seconds=BASE, max_seconds=CAP, jitter=lambda: 0.0), store


def error(code: int | None, kind: LastFmErrorKind = LastFmErrorKind.UNAVAILABLE) -> LastFmError:
    return LastFmError(kind, code, Delivery.REJECTED)


def probe_raising(failure: LastFmError | None):
    async def call() -> None:
        if failure is not None:
            raise failure

    return call


# --- G-1: el disyuntor ------------------------------------------------------------------


async def test_g1_un_29_abre_y_vencido_el_plazo_sigue_cerrado() -> None:
    gate, store = make_gate()
    await gate.record_auth_failure(error(29))
    assert (await gate.state()).breaker_open
    store.until = EXPIRED  # el plazo ya venció, pero nadie ha sondeado

    state = await gate.state()

    assert state.breaker_open
    assert not state.now_playing_allowed
    assert not state.worker_sends_allowed


async def test_g1_sonda_ok_cierra_y_pone_el_contador_a_cero() -> None:
    gate, store = make_gate()
    store.until, store.count = EXPIRED, 3

    result = await gate.probe(probe_raising(None))

    assert result is ProbeResult.REOPENED
    assert (await gate.state()).now_playing_allowed
    assert store.count == 0


async def test_g1_sonda_con_29_dobla_la_espera() -> None:
    gate, store = make_gate()
    store.until, store.count = EXPIRED, 1

    result = await gate.probe(probe_raising(error(29)))

    assert result is ProbeResult.RATE_LIMITED
    assert store.count == 2
    assert store.until == NOW + timedelta(seconds=2 * BASE)


@pytest.mark.parametrize("code", [None, 8, 11, 16])
async def test_g1_otro_resultado_de_la_sonda_no_dobla_ni_sube_el_contador(code: int | None) -> None:
    gate, store = make_gate()
    store.until, store.count = EXPIRED, 2

    result = await gate.probe(probe_raising(error(code)))

    assert result is ProbeResult.STILL_CLOSED
    assert store.count == 2
    assert (await gate.state()).breaker_open
    assert store.until == NOW + timedelta(seconds=2 * BASE)  # sólo la reserva movió el plazo


async def test_g1_sonda_not_sent_deja_cerrado() -> None:
    gate, store = make_gate()
    store.until, store.count = EXPIRED, 1

    result = await gate.probe(probe_raising(LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.NOT_SENT)))

    assert result is ProbeResult.STILL_CLOSED
    assert store.count == 1


@pytest.mark.parametrize(
    ("code", "reason"),
    [(26, StopReason.SUSPENDED), (10, StopReason.INVALID_KEY), (13, StopReason.BAD_SIGNATURE)],
)
async def test_g1_sonda_con_26_10_o_13_para_y_el_disyuntor_queda_como_estaba(
    code: int, reason: StopReason
) -> None:
    gate, store = make_gate()
    store.until, store.count = EXPIRED, 2

    result = await gate.probe(probe_raising(error(code, LastFmErrorKind.INSTANCE_REJECTED)))

    assert result is ProbeResult.STOPPED
    assert store.stop_reason is reason
    assert store.count == 2
    assert store.until is not None


async def test_g1_la_sonda_no_llama_antes_de_vencer_ni_con_parada_ni_sin_disyuntor() -> None:
    gate, store = make_gate()
    calls: list[int] = []

    async def call() -> None:
        calls.append(1)

    assert await gate.probe(call) is ProbeResult.NOT_DUE  # disyuntor cerrado del todo

    store.until = NOW + timedelta(minutes=5)
    assert await gate.probe(call) is ProbeResult.NOT_DUE  # plazo sin vencer

    store.until, store.stop_reason = EXPIRED, StopReason.SUSPENDED
    assert await gate.probe(call) is ProbeResult.NOT_DUE  # con parada no se sonda
    assert calls == []


async def test_g1_la_segunda_sonda_no_recibe_la_reserva() -> None:
    gate, store = make_gate()
    store.until, store.count = EXPIRED, 1
    calls: list[int] = []

    async def call() -> None:
        calls.append(1)

    assert await gate.probe(call) is ProbeResult.REOPENED
    store.until, store.count = EXPIRED, 1
    assert await store.reserve_probe(lambda n: BASE)
    assert await gate.probe(call) is ProbeResult.NOT_DUE  # el plazo ya se movió
    assert calls == [1]


async def test_g1_un_29_fuera_de_la_sonda_usa_greatest_y_cuenta() -> None:
    gate, store = make_gate()
    store.until = NOW + timedelta(hours=2)

    await gate.record_auth_failure(error(29))

    assert store.count == 1
    assert store.until == NOW + timedelta(hours=2)  # no acorta un plazo más largo


def test_g1_espera_min_tope_base_por_potencia_con_jitter() -> None:
    def wait(count: int, jitter: float = 0.0) -> float:
        return rate_limit_wait_seconds(count, base_seconds=BASE, max_seconds=CAP, jitter_fraction=jitter)

    assert [wait(n) for n in (1, 2, 3, 7, 8, 100)] == [60, 120, 240, 3600, 3600, 3600]
    assert wait(1, 0.2) == pytest.approx(72)
    assert wait(1, 5.0) == pytest.approx(72)  # el jitter nunca pasa de +20 %


# --- G-2: paradas, arranque y auth ------------------------------------------------------


async def test_g2_26_deja_suspended_y_10_con_13_las_repuestas_se_limpian_al_arrancar() -> None:
    gate, store = make_gate()
    await gate.record_auth_failure(error(10, LastFmErrorKind.INSTANCE_REJECTED))
    assert store.stop_reason is StopReason.INVALID_KEY
    assert await gate.clear_startup_stops()
    assert store.stop_reason is None

    # Un 13 de auth no para (ADR-0034: «13 con sonda en 13»); solo la sonda del worker.
    await gate.record_auth_failure(error(13, LastFmErrorKind.INSTANCE_REJECTED))
    assert store.stop_reason is None
    await gate.record_signature_stop()
    assert store.stop_reason is StopReason.BAD_SIGNATURE
    assert await gate.clear_startup_stops()
    assert store.stop_reason is None


async def test_g2_el_26_sobrevive_al_arranque_y_no_se_degrada() -> None:
    gate, store = make_gate()
    await gate.record_auth_failure(error(26, LastFmErrorKind.INSTANCE_REJECTED))
    await gate.record_auth_failure(error(10, LastFmErrorKind.INSTANCE_REJECTED))

    assert not await gate.clear_startup_stops()

    assert store.stop_reason is StopReason.SUSPENDED
    assert not (await gate.state()).auth_allowed


async def test_g2_clear_stop_solo_actua_con_suspended() -> None:
    gate, store = make_gate()
    store.stop_reason = StopReason.INVALID_KEY
    assert not await gate.clear_suspended()
    assert store.stop_reason is StopReason.INVALID_KEY

    store.stop_reason = StopReason.SUSPENDED
    assert await gate.clear_suspended()
    assert store.stop_reason is None


@pytest.mark.parametrize("code", [None, 4, 8, 11, 14, 15, 16])
async def test_g2_otros_codigos_no_escriben_nada(code: int | None) -> None:
    gate, store = make_gate()

    await gate.record_auth_failure(error(code))

    assert (store.stop_reason, store.until, store.count) == (None, None, 0)


class RecordingGateway:
    def __init__(self, failure: LastFmError | None = None) -> None:
        self.failure = failure
        self.calls = 0

    def get_token(self) -> str:
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        return "token"


def make_service(gate: LastFmGate) -> LastFmLinkService:
    return LastFmLinkService(
        SimpleNamespace(),  # type: ignore[arg-type]
        lambda: SimpleNamespace(),  # type: ignore[arg-type,return-value]
        lambda: None,
        lambda: None,
        lambda credentials, url: RecordingGateway(),
        gate=gate,
    )


async def test_g2_la_auth_falla_como_hoy_con_parada_sin_llamar_a_lastfm() -> None:
    gate, store = make_gate()
    store.stop_reason = StopReason.SUSPENDED
    gateway = RecordingGateway()
    service = make_service(gate)
    try:
        with pytest.raises(LastFmInstanceRejectedError):
            await service._call(gateway.get_token)
    finally:
        service.shutdown()

    assert gateway.calls == 0


async def test_g2_la_auth_pasa_con_el_disyuntor_abierto_y_un_exito_no_lo_cierra() -> None:
    gate, store = make_gate()
    store.until, store.count = EXPIRED, 2
    gateway = RecordingGateway()
    service = make_service(gate)
    try:
        assert await service._call(gateway.get_token) == "token"
    finally:
        service.shutdown()

    assert gateway.calls == 1
    assert store.until == EXPIRED and store.count == 2


@pytest.mark.parametrize(
    ("code", "kind"),
    [(29, LastFmErrorKind.UNAVAILABLE), (26, LastFmErrorKind.INSTANCE_REJECTED)],
)
async def test_g2_la_auth_registra_29_y_26_en_la_puerta(code: int, kind: LastFmErrorKind) -> None:
    gate, store = make_gate()
    gateway = RecordingGateway(error(code, kind))
    service = make_service(gate)
    try:
        with pytest.raises(Exception):  # noqa: B017 - el tipo lo cubre otra prueba; aquí importa la anotación
            await service._call(gateway.get_token)
    finally:
        service.shutdown()

    if code == 29:
        assert store.count == 1 and store.until is not None
    else:
        assert store.stop_reason is StopReason.SUSPENDED
