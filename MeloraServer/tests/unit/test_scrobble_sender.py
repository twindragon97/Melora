"""El turno y el bucle del worker que envía scrobbles, con dobles de store, puerta y cliente."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest

from melora.lastfm.gate import GateState, ProbeResult as GateProbeResult, StopReason
from melora.lastfm.pacer import Grant, LastFmPacer, PacerSettings, Priority, TokenBucket
from melora.lastfm.scrobble_outbox_store import ClaimedBatch, ClaimedRow
from melora.lastfm.scrobble_outcome import OutboxState
from melora.providers.lastfm_client import (
    Delivery,
    LastFmError,
    LastFmErrorKind,
    ScrobbleResult,
    ScrobbleStatus,
)
from melora.worker import scrobble_sender
from melora.worker.scrobble_sender import ScrobbleSender, run_scrobble_sender_loop

NOW = datetime(2026, 10, 30, 13, 0, 0, tzinfo=UTC)
USER = uuid.UUID(int=7)
SECRET_SK = "SK-que-no-debe-salir"
ARTIST = "Artista Secreto"
OPEN = GateState(None, None, 0)


class FakePacer:
    """Doble de `LastFmPacer`: concede o niega según `granted` y anota clase, éxitos y si hubo cuerpo."""

    def __init__(self, granted: bool = True) -> None:
        self.granted = granted
        self.priorities: list[Priority] = []
        self.successes: list[int] = []
        self.refunds = TokenBucket(100.0, lambda: 0.0)  # sube 1 por cada `release_unused`
        self.events: list[str] | None = None

    @asynccontextmanager
    async def permit(self, priority: Priority):  # noqa: ANN201
        self.priorities.append(priority)
        yield Grant(self.refunds if self.granted else None)

    async def note_success(self) -> None:
        self.successes.append(1)
        if self.events is not None:
            self.events.append("successes")

    @asynccontextmanager
    async def exclusive(self):  # noqa: ANN201
        yield True


def _batch(count: int = 2) -> ClaimedBatch:
    rows = tuple(
        ClaimedRow(uuid.UUID(int=100 + i), str(1761800000 + i), ARTIST, f"Pista {i}", None, None, 0)
        for i in range(count)
    )
    return ClaimedBatch(USER, NOW, rows, NOW, b"cipher", 1)


class FakeStore:
    def __init__(self, batch: ClaimedBatch | None = None) -> None:
        self.batch = batch
        self.calls: list[str] = []
        self.plans: list[object] = []
        self.next_user_args: list[uuid.UUID | None] = []

    async def sweep_stale_sending(self) -> int:
        self.calls.append("sweep")
        return 0

    async def next_user_with_turn(self, after: uuid.UUID | None = None) -> uuid.UUID | None:
        self.calls.append("next_user")
        self.next_user_args.append(after)
        return USER if self.batch is not None else None

    async def claim_batch(self, user_id: uuid.UUID, *, window: timedelta) -> ClaimedBatch | None:
        self.calls.append("claim")
        return self.batch

    async def apply_plan(self, user_id: uuid.UUID, claim: datetime, plan: object) -> int:
        self.calls.append("apply")
        self.plans.append(plan)
        return len(plan.rows)  # type: ignore[attr-defined]

    async def mark_link_auth_error(self, user_id: uuid.UUID, linked_at: datetime) -> bool:
        self.calls.append("mark_auth_error")
        return True


class FakeGate:
    def __init__(self, state: GateState = OPEN) -> None:
        self._state = state
        self.calls: list[str] = []
        self.failures: list[LastFmError] = []
        self.signature_stops = 0
        self.pro_required_records = 0
        self.probe_result = GateProbeResult.NOT_DUE
        self.probe_calls_client = False

    async def state(self) -> GateState:
        self.calls.append("state")
        return self._state

    async def probe(self, call):  # noqa: ANN001, ANN201
        self.calls.append("probe")
        if self.probe_calls_client:
            await call()
        return self.probe_result

    async def record_auth_failure(self, error: LastFmError) -> None:
        self.failures.append(error)

    async def record_signature_stop(self) -> None:
        self.signature_stops += 1

    async def record_pro_required(self) -> bool:
        self.pro_required_records += 1
        return True


class FakeClient:
    def __init__(self, scrobble_outcome=None, token_outcome=None) -> None:  # noqa: ANN001
        self.scrobble_outcome = scrobble_outcome
        self.token_outcome = token_outcome
        self.calls: list[str] = []
        self.session_keys: list[str] = []

    def scrobble(self, session_key, entries):  # noqa: ANN001, ANN201
        self.calls.append("scrobble")
        self.session_keys.append(session_key)
        if isinstance(self.scrobble_outcome, Exception):
            raise self.scrobble_outcome
        if self.scrobble_outcome is None:
            return [ScrobbleResult(str(e.timestamp),ScrobbleStatus.ACCEPTED, None) for e in entries]
        return self.scrobble_outcome

    def get_token(self) -> str:
        self.calls.append("get_token")
        if isinstance(self.token_outcome, Exception):
            raise self.token_outcome
        return "token"


@pytest.fixture(autouse=True)
def _decrypt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scrobble_sender, "decrypt_field", lambda *args: SECRET_SK.encode())


def _sender(
    store: FakeStore, gate: FakeGate, client: FakeClient, pacer: FakePacer | None = None, **overrides: object
) -> ScrobbleSender:
    options: dict[str, object] = {
        "window": timedelta(days=14),
        "max_attempts": 10,
        "idle_seconds": 1.0,
        "clock": lambda: NOW,
        "jitter": lambda: 0.0,
    }
    options.update(overrides)
    return ScrobbleSender(  # type: ignore[arg-type]
        store, gate, pacer or FakePacer(), client, lambda: object(), **options
    )


async def test_parada_no_reclama_ni_llama() -> None:
    store, client = FakeStore(_batch()), FakeClient()
    gate = FakeGate(GateState(StopReason.SUSPENDED, None, 0))
    assert await _sender(store, gate, client).run_turn() is False
    assert client.calls == [] and "claim" not in store.calls and "next_user" not in store.calls
    assert "probe" not in gate.calls


async def test_disyuntor_cerrado_sondea_y_no_reclama() -> None:
    store, client = FakeStore(_batch()), FakeClient()
    gate = FakeGate(GateState(None, NOW - timedelta(seconds=5), 1))
    gate.probe_calls_client = True
    assert await _sender(store, gate, client).run_turn() is True
    assert "probe" in gate.calls
    assert client.calls == ["get_token"]
    assert "claim" not in store.calls and "next_user" not in store.calls


async def test_disyuntor_sin_derecho_a_sondear_no_hace_nada() -> None:
    store, client = FakeStore(_batch()), FakeClient()
    gate = FakeGate(GateState(None, NOW + timedelta(seconds=5), 1))
    assert await _sender(store, gate, client).run_turn() is False
    assert client.calls == [] and "claim" not in store.calls


async def test_flujo_feliz_envia_con_la_sk_y_aplica_accepted() -> None:
    store, gate, client = FakeStore(_batch(2)), FakeGate(), FakeClient()
    assert await _sender(store, gate, client).run_turn() is True
    assert store.calls == ["sweep", "next_user", "claim", "apply"]
    assert client.session_keys == [SECRET_SK]
    assert [row.state for row in store.plans[0].rows] == [OutboxState.ACCEPTED] * 2  # type: ignore[attr-defined]
    assert gate.failures == []


async def test_cursor_avanza_al_usuario_atendido() -> None:
    store, gate, client = FakeStore(_batch()), FakeGate(), FakeClient()
    sender = _sender(store, gate, client)
    await sender.run_turn()
    await sender.run_turn()
    assert store.next_user_args == [None, USER]


async def test_maybe_delivered_deja_unconfirmed_y_no_reintenta() -> None:
    store, gate = FakeStore(_batch()), FakeGate()
    client = FakeClient(LastFmError(LastFmErrorKind.UNAVAILABLE, None, Delivery.MAYBE_DELIVERED))
    await _sender(store, gate, client).run_turn()
    assert [row.state for row in store.plans[0].rows] == [OutboxState.UNCONFIRMED] * 2  # type: ignore[attr-defined]
    assert client.calls == ["scrobble"]


async def test_excepcion_inesperada_del_cliente_es_unconfirmed() -> None:
    store, gate, client = FakeStore(_batch()), FakeGate(), FakeClient(RuntimeError("boom"))
    await _sender(store, gate, client).run_turn()
    assert [row.state for row in store.plans[0].rows] == [OutboxState.UNCONFIRMED] * 2  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("token_outcome", "expected_state", "expected_gate_code"),
    [
        (None, OutboxState.DROPPED, None),
        (LastFmError(LastFmErrorKind.PERMANENT, 13, Delivery.REJECTED), OutboxState.PENDING, 13),
        (LastFmError(LastFmErrorKind.UNAVAILABLE, 16, Delivery.REJECTED), OutboxState.PENDING, None),
    ],
    ids=["sonda_bien", "sonda_en_13", "sonda_inconcluyente"],
)
async def test_error_13_sondea_con_get_token_y_vuelve_a_planificar(
    token_outcome: object, expected_state: OutboxState, expected_gate_code: int | None
) -> None:
    store, gate = FakeStore(_batch()), FakeGate()
    client = FakeClient(LastFmError(LastFmErrorKind.PERMANENT, 13, Delivery.REJECTED), token_outcome)
    await _sender(store, gate, client).run_turn()
    assert client.calls == ["scrobble", "get_token"]
    assert [row.state for row in store.plans[0].rows] == [expected_state] * 2  # type: ignore[attr-defined]
    # El 13 confirmado por la sonda para por su camino propio, no por `record_auth_failure`.
    assert gate.failures == []
    assert gate.signature_stops == (0 if expected_gate_code is None else 1)


@pytest.mark.parametrize("probe_code", [26, 29, 10])
async def test_codigo_de_la_puerta_en_la_sonda_se_anota_y_el_plan_sigue_inconcluso(probe_code: int) -> None:
    store, gate = FakeStore(_batch()), FakeGate()
    client = FakeClient(
        LastFmError(LastFmErrorKind.PERMANENT, 13, Delivery.REJECTED),
        LastFmError(LastFmErrorKind.UNAVAILABLE, probe_code, Delivery.REJECTED),
    )
    await _sender(store, gate, client).run_turn()
    assert [f.error_code for f in gate.failures] == [probe_code]
    assert gate.signature_stops == 0
    assert [row.state for row in store.plans[0].rows] == [OutboxState.PENDING] * 2  # type: ignore[attr-defined]


async def test_error_29_senala_a_la_puerta_y_deja_pending() -> None:
    store, gate = FakeStore(_batch()), FakeGate()
    client = FakeClient(LastFmError(LastFmErrorKind.UNAVAILABLE, 29, Delivery.REJECTED))
    await _sender(store, gate, client).run_turn()
    assert [f.error_code for f in gate.failures] == [29]
    assert [row.state for row in store.plans[0].rows] == [OutboxState.PENDING] * 2  # type: ignore[attr-defined]


async def test_error_9_no_senala_a_la_puerta_y_deja_pending(caplog: pytest.LogCaptureFixture) -> None:
    store, gate = FakeStore(_batch()), FakeGate()
    client = FakeClient(LastFmError(LastFmErrorKind.PERMANENT, 9, Delivery.REJECTED))
    with caplog.at_level(logging.WARNING):
        await _sender(store, gate, client).run_turn()
    assert gate.failures == []
    assert [row.state for row in store.plans[0].rows] == [OutboxState.PENDING] * 2  # type: ignore[attr-defined]
    assert "code=9" in caplog.text
    assert store.calls[-1] == "mark_auth_error"


async def test_fallo_de_descifrado_no_envia_y_devuelve_el_lote_a_pending(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_args: object) -> bytes:
        raise ValueError("clave rota")

    monkeypatch.setattr(scrobble_sender, "decrypt_field", broken)
    store, gate, client = FakeStore(_batch()), FakeGate(), FakeClient()
    with caplog.at_level(logging.INFO):
        assert await _sender(store, gate, client).run_turn() is False
    assert client.calls == []
    plan = store.plans[0]
    assert [row.state for row in plan.rows] == [OutboxState.PENDING] * 2  # type: ignore[attr-defined]
    assert [row.attempts for row in plan.rows] == [0, 0]  # type: ignore[attr-defined]
    assert "decrypt_failed" in caplog.text and "ValueError" in caplog.text
    assert "clave rota" not in caplog.text


async def test_sk_vacia_tampoco_se_envia(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scrobble_sender, "decrypt_field", lambda *args: b"")
    store, gate, client = FakeStore(_batch()), FakeGate(), FakeClient()
    await _sender(store, gate, client).run_turn()
    assert client.calls == []
    assert [row.state for row in store.plans[0].rows] == [OutboxState.PENDING] * 2  # type: ignore[attr-defined]


async def test_el_registro_no_lleva_sk_ni_nombres(caplog: pytest.LogCaptureFixture) -> None:
    store, gate = FakeStore(_batch()), FakeGate()
    client = FakeClient(LastFmError(LastFmErrorKind.PERMANENT, 9, Delivery.REJECTED))
    with caplog.at_level(logging.DEBUG):
        await _sender(store, gate, client).run_turn()
    assert SECRET_SK not in caplog.text and ARTIST not in caplog.text and "Pista" not in caplog.text


async def test_sin_permiso_no_se_reclama_ni_se_llama_y_la_fila_sigue_pendiente() -> None:
    store, gate, client, pacer = FakeStore(_batch()), FakeGate(), FakeClient(), FakePacer(granted=False)
    assert await _sender(store, gate, client, pacer).run_turn() is False
    assert pacer.priorities == [Priority.P2]
    assert client.calls == []
    assert "claim" not in store.calls and "apply" not in store.calls


async def test_scrobbles_piden_permiso_de_fondo_p2() -> None:
    store, gate, client, pacer = FakeStore(_batch()), FakeGate(), FakeClient(), FakePacer()
    await _sender(store, gate, client, pacer).run_turn()
    assert pacer.priorities == [Priority.P2]


async def test_cada_lote_aceptado_anota_un_exito() -> None:
    store, gate, client, pacer = FakeStore(_batch()), FakeGate(), FakeClient(), FakePacer()
    sender = _sender(store, gate, client, pacer)
    await sender.run_turn()
    assert pacer.successes == [1]


async def test_el_exito_se_anota_despues_de_aplicar_el_plan() -> None:
    store, gate, client, pacer = FakeStore(_batch()), FakeGate(), FakeClient(), FakePacer()
    pacer.events = store.calls
    sender = _sender(store, gate, client, pacer)
    for _ in range(20):
        await sender.run_turn()
    assert store.calls[-1] == "successes"
    assert store.calls[-2] == "apply"


@pytest.mark.parametrize("code", [29, 9, 16])
async def test_un_error_de_last_fm_no_suma_exitos(code: int) -> None:
    store, gate, pacer = FakeStore(_batch()), FakeGate(), FakePacer()
    client = FakeClient(LastFmError(LastFmErrorKind.UNAVAILABLE, code, Delivery.REJECTED))
    sender = _sender(store, gate, client, pacer)
    for _ in range(20):
        await sender.run_turn()
    assert pacer.successes == []


async def test_bucle_sobrevive_a_una_excepcion_y_para_con_stop() -> None:
    stop = asyncio.Event()
    turns = 0
    pauses = 0

    async def run_turn() -> bool:
        nonlocal turns
        turns += 1
        if turns == 1:
            raise RuntimeError("boom")
        if turns == 3:
            stop.set()
        return False

    async def pause(_stop: asyncio.Event, _seconds: float) -> None:
        nonlocal pauses
        pauses += 1

    await run_scrobble_sender_loop(stop, run_turn=run_turn, idle_seconds=1.0, pause=pause)
    assert turns == 3 and pauses == 3


# --- No se gastan fichas sin petición, y el cursor sólo avanza con permiso -------------------


class SimClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class RateStore:
    async def read_rate(self) -> float:
        return 1.0

    async def record_successes(self, count: int, settings: PacerSettings) -> None:
        return None


class EmptyLoveStore:
    """Sin loves en cola: `claim_next` devuelve `None` siempre."""

    async def sweep_stale_sending(self) -> int:
        return 0

    async def next_user_with_turn(self, after: uuid.UUID | None = None) -> uuid.UUID | None:
        return None

    async def claim_next(self, user_id: uuid.UUID, *, window: timedelta) -> None:
        return None


PRO_REQUIRED_STATE = GateState(None, None, 0, pro_required_since=NOW)
LOVE_ONLY_USER = uuid.UUID(int=1)  # antes que USER en el orden del cursor


class RecordingLoveStore:
    """Cola de love de un solo usuario; anota las veces que se consulta y se reclama."""

    def __init__(self, user: uuid.UUID, love: object | None = None) -> None:
        self.user = user
        self.love = love
        self.next_user_calls = 0
        self.claims = 0
        self.plans: list[object] = []

    async def sweep_stale_sending(self) -> int:
        return 0

    async def next_user_with_turn(self, after: uuid.UUID | None = None) -> uuid.UUID | None:
        self.next_user_calls += 1
        return self.user

    async def claim_next(self, user_id: uuid.UUID, *, window: timedelta) -> object | None:
        self.claims += 1
        return self.love

    async def apply_plan(self, love: object, plan: object) -> bool:
        self.plans.append(plan)
        return True


class LoveClient(FakeClient):
    def __init__(self, love_outcome: Exception | None = None) -> None:
        super().__init__()
        self.love_outcome = love_outcome

    def love(self, session_key, artist, track):  # noqa: ANN001, ANN201
        self.calls.append("love")
        if self.love_outcome is not None:
            raise self.love_outcome


def _claimed_love() -> object:
    from melora.lastfm.love_queue_store import ClaimedLove

    return ClaimedLove(
        USER, uuid.UUID(int=500), "love", ARTIST, "Pista", 0, 1, NOW, NOW, b"cipher", 1
    )


async def test_con_pro_required_se_envian_scrobbles_y_no_se_reclama_love() -> None:
    store, client = FakeStore(_batch()), FakeClient()
    love_store = RecordingLoveStore(USER, _claimed_love())
    sender = _sender(store, FakeGate(PRO_REQUIRED_STATE), client, love_store=love_store)
    assert await sender.run_turn() is True
    assert client.calls == ["scrobble"]
    assert love_store.claims == 0


async def test_con_pro_required_un_usuario_solo_con_loves_no_gasta_el_turno_de_scrobbles() -> None:
    store, client = FakeStore(_batch()), FakeClient()
    love_store = RecordingLoveStore(LOVE_ONLY_USER, _claimed_love())
    sender = _sender(store, FakeGate(PRO_REQUIRED_STATE), client, love_store=love_store)
    assert await sender.run_turn() is True
    assert client.calls == ["scrobble"]
    assert love_store.next_user_calls == 0
    assert sender._cursor == USER  # noqa: SLF001 - el cursor avanza con el usuario de scrobbles


async def test_sin_pro_required_la_cola_de_love_sigue_compitiendo_por_el_turno() -> None:
    love_store = RecordingLoveStore(LOVE_ONLY_USER)
    sender = _sender(FakeStore(_batch()), FakeGate(), FakeClient(), love_store=love_store)
    await sender.run_turn()
    assert love_store.next_user_calls == 1


async def test_un_33_en_love_registra_pro_required_y_no_un_fallo_de_autenticacion() -> None:
    error = LastFmError(LastFmErrorKind.PRO_REQUIRED, 33, Delivery.NOT_SENT)
    gate, client = FakeGate(), LoveClient(error)
    love_store = RecordingLoveStore(USER, _claimed_love())
    sender = _sender(FakeStore(None), gate, client, love_store=love_store)
    assert await sender.run_turn() is True
    assert client.calls == ["love"]
    assert gate.pro_required_records == 1
    assert gate.failures == []
    assert len(love_store.plans) == 1


class RoundRobinStore(FakeStore):
    """Todos los usuarios tienen siempre cola; el orden lo da el cursor, como en SQL."""

    def __init__(self, users: list[uuid.UUID]) -> None:
        super().__init__(_batch())
        self.users = sorted(users)
        self.claimed: list[uuid.UUID] = []

    async def next_user_with_turn(self, after: uuid.UUID | None = None) -> uuid.UUID | None:
        self.next_user_args.append(after)
        return next((user for user in self.users if after is None or user > after), self.users[0])

    async def claim_batch(self, user_id: uuid.UUID, *, window: timedelta) -> ClaimedBatch | None:
        self.claimed.append(user_id)
        return self.batch


def _real_pacer_sender(store: FakeStore, client: FakeClient, clock: SimClock) -> tuple[ScrobbleSender, LastFmPacer]:
    pacer = LastFmPacer(RateStore(), PacerSettings(), clock)
    sender = _sender(store, FakeGate(), client, pacer, love_store=EmptyLoveStore())  # type: ignore[arg-type]
    return sender, pacer


async def test_la_sonda_del_disyuntor_espera_al_cerrojo_del_pacer() -> None:
    client = FakeClient()
    gate = FakeGate(GateState(None, NOW - timedelta(seconds=5), 1))
    gate.probe_calls_client = True
    clock = SimClock()
    pacer = LastFmPacer(RateStore(), PacerSettings(), clock)
    sender = _sender(FakeStore(), gate, client, pacer)  # type: ignore[arg-type]
    async with pacer.permit(Priority.P0):  # otra petición en vuelo
        turn = asyncio.create_task(sender.run_turn())
        await asyncio.sleep(0.05)
        assert client.calls == []
    assert await turn is True
    assert client.calls == ["get_token"]


async def _drive(sender: ScrobbleSender, clock: SimClock, seconds: float) -> None:
    """Como el bucle real: si el turno no hizo petición, duerme `idle_seconds`."""
    end = clock.now + seconds
    while clock.now < end:
        if not await sender.run_turn():
            clock.now += sender.idle_seconds


async def test_sin_permiso_el_cursor_no_avanza() -> None:
    store = RoundRobinStore([uuid.UUID(int=1), uuid.UUID(int=2)])
    sender = _sender(store, FakeGate(), FakeClient(), FakePacer(granted=False))
    for _ in range(3):
        await sender.run_turn()
    assert store.next_user_args == [None, None, None]


async def test_con_permiso_pero_sin_trabajo_se_devuelve_la_ficha() -> None:
    store, client = FakeStore(None), FakeClient()
    store.next_user_with_turn = lambda after=None: _user_coro()  # type: ignore[method-assign]
    pacer = FakePacer()
    sender = _sender(store, FakeGate(), client, pacer)
    assert await sender.run_turn() is False
    assert pacer.refunds.tokens == 1.0  # el lote era `None`: ninguna petición


async def _user_coro() -> uuid.UUID:
    return USER


async def test_con_scrobbles_y_sin_loves_la_tasa_sostenida_es_la_aprobada() -> None:
    clock, client = SimClock(), FakeClient()
    sender, _ = _real_pacer_sender(FakeStore(_batch()), client, clock)
    await _drive(sender, clock, 1000.0)
    assert 0.78 <= len(client.calls) / 1000.0 <= 0.81  # 0,80 de fondo


async def test_la_interactiva_no_se_gasta_si_no_hay_loves() -> None:
    clock = SimClock()
    sender, pacer = _real_pacer_sender(FakeStore(_batch()), FakeClient(), clock)
    await _drive(sender, clock, 1000.0)
    # Sin loves, la interactiva se llena hasta su tope: el permiso de love no la drena en vacío.
    assert pacer._core._interactive.tokens == pytest.approx(PacerSettings().interactive_capacity)  # noqa: SLF001


async def test_dos_usuarios_con_cola_alternan_sin_rachas() -> None:
    first, second = uuid.UUID(int=1), uuid.UUID(int=2)
    store, clock = RoundRobinStore([first, second]), SimClock()
    sender, _ = _real_pacer_sender(store, FakeClient(), clock)
    await _drive(sender, clock, 300.0)
    assert len(store.claimed) > 100
    assert all(a != b for a, b in zip(store.claimed, store.claimed[1:], strict=False))


class StoppingPacer(FakePacer):
    """Doble de un permiso que esperó el cerrojo: mientras esperaba, otra petición recibió un 26."""

    def __init__(self, gate: FakeGate) -> None:
        super().__init__()
        self._gate = gate

    @asynccontextmanager
    async def permit(self, priority: Priority):  # noqa: ANN201
        self._gate._state = GateState(StopReason.SUSPENDED, None, 0)
        async with super().permit(priority) as grant:
            yield grant


async def test_la_puerta_se_vuelve_a_mirar_tras_esperar_el_permiso() -> None:
    store, client, gate = FakeStore(_batch()), FakeClient(), FakeGate()
    pacer = StoppingPacer(gate)
    sender = _sender(store, gate, client, pacer)
    assert await asyncio.wait_for(sender.run_turn(), timeout=5) is False
    assert "claim" not in store.calls and client.calls == []


async def test_la_ficha_se_devuelve_si_la_puerta_se_cerro_durante_la_espera() -> None:
    store, gate = FakeStore(_batch()), FakeGate()
    pacer = StoppingPacer(gate)
    before = pacer.refunds.tokens
    await asyncio.wait_for(_sender(store, gate, FakeClient(), pacer).run_turn(), timeout=5)
    assert pacer.refunds.tokens == before + 1


async def test_el_cursor_avanza_aunque_el_turno_lance_una_excepcion() -> None:
    class FailingStore(FakeStore):
        async def claim_batch(self, user_id: uuid.UUID, *, window: timedelta) -> ClaimedBatch | None:
            raise RuntimeError("fallo persistente")

    sender = _sender(FailingStore(_batch()), FakeGate(), FakeClient())
    with pytest.raises(RuntimeError):
        await sender.run_turn()
    assert sender._cursor == USER
