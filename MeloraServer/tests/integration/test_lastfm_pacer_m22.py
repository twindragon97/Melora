"""M23a S5i: el pacer conectado al envío de M22, contra PostgreSQL real (`melora_ci`).

Sender, pacer (`PostgresPacerStore`), puerta y almacenes son los reales con el motor del rol `melora_worker`;
el rol `melora_app` hace de `api` en los 29 simultáneos. Sólo el transporte HTTP es un doble y el reloj del pacer
es inyectable (`PacerClock`): congelado no hay fichas, y `advance` las da sin esperar.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import text

from melora.data.engine import create_app_engine
from melora.lastfm.gate import LastFmGate
from melora.lastfm.gate_store import PostgresGateStore
from melora.lastfm.love_queue_store import LoveQueueStore
from melora.lastfm.pacer import Priority
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.providers.lastfm_client import Delivery, LastFmClient, LastFmError, LastFmErrorKind
from melora.worker.scrobble_sender import ScrobbleSender, run_scrobble_sender_loop
from tests.integration.pacer_support import PacerClock, make_pacer
from tests.integration.seed_playback import insertar_pista
from tests.integration.test_scrobble_sender_t import (  # noqa: F401 - fixtures de pytest
    _CREDENTIALS,
    _WINDOW,
    _accept_all,
    _base,
    _error_body,
    _fetch,
    _migrated,
    _params,
    _rows,
    _user,
    keyring,
    owner_engine,
    users,
    worker_engine,
)

_RATE_LIMIT = 29


class Rig:
    """Sender real con pacer real y Last.fm doble; guarda las peticiones por método."""

    def __init__(self, worker_engine, keyring, responder, clock: PacerClock) -> None:
        self.requests: list[dict[str, str]] = []
        self.clock = clock

        def handler(request: httpx.Request) -> httpx.Response:
            params = _params(request)
            self.requests.append(params)
            return responder(params)

        self.pacer = make_pacer(worker_engine, clock)
        self.sender = ScrobbleSender(
            ScrobbleOutboxStore(worker_engine),
            LastFmGate(PostgresGateStore(worker_engine), base_seconds=1.0, max_seconds=10.0, jitter=lambda: 0.0),
            self.pacer,
            LastFmClient(_CREDENTIALS, httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)),
            lambda: keyring,
            window=_WINDOW,
            max_attempts=10,
            idle_seconds=7.5,
            jitter=lambda: 0.0,
            love_store=LoveQueueStore(worker_engine),
        )

    def methods(self, *names: str) -> list[dict[str, str]]:
        return [params for params in self.requests if params["method"] in names]


@pytest.fixture
def make_rig(worker_engine, keyring):
    def build(responder=_accept_all, *, generous: bool = True) -> Rig:
        return Rig(worker_engine, keyring, responder, PacerClock(generous=generous))

    return build


@pytest.fixture(autouse=True)
async def _clean_pacer_state(owner_engine):
    await _set_state(owner_engine, rate=1.0, streak=0)
    yield
    await _set_state(owner_engine, rate=1.0, streak=0)


@pytest.fixture
async def loves(owner_engine):
    created: list[tuple[uuid.UUID, uuid.UUID]] = []
    yield created
    async with owner_engine.begin() as connection:
        for user_id, track_id in created:
            for table in ("lastfm_love_queue", "lastfm_love_sent"):
                await connection.execute(text(f"DELETE FROM {table} WHERE user_id = :u"), {"u": user_id})
            artist = (
                await connection.execute(text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_id})
            ).scalar_one_or_none()
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track_id})
            if artist is not None:
                await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})


async def _set_state(owner_engine, *, rate: float, streak: int) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_instance_state SET rate_per_second = :r, success_streak = :s WHERE id = 1"),
            {"r": rate, "s": streak},
        )


async def _state(owner_engine):
    async with owner_engine.connect() as connection:
        result = await connection.execute(text("SELECT * FROM lastfm_instance_state WHERE id = 1"))
        return result.mappings().one()


async def _open_breaker(owner_engine, *, due_in_seconds: float, count: int = 3) -> None:
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE lastfm_instance_state SET consecutive_rate_limits = :c, "
                "rate_limited_until = now() + make_interval(secs => :s) WHERE id = 1"
            ),
            {"c": count, "s": due_in_seconds},
        )


async def _queue_love(owner_engine, loves, user_id: uuid.UUID) -> uuid.UUID:
    async with owner_engine.begin() as connection:
        track_id = await insertar_pista(connection)
        await connection.execute(
            text(
                "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track, attempts, "
                "next_attempt_at, created_at) VALUES (:u, :t, 'love', 'Artista', 'Pista', 0, "
                "now() - interval '1 minute', now() - interval '5 minutes')"
            ),
            {"u": user_id, "t": track_id},
        )
    loves.append((user_id, track_id))
    return track_id


async def _love_queued(owner_engine, user_id: uuid.UUID, track_id: uuid.UUID) -> bool:
    async with owner_engine.connect() as connection:
        found = await connection.execute(
            text("SELECT 1 FROM lastfm_love_queue WHERE user_id = :u AND track_id = :t"),
            {"u": user_id, "t": track_id},
        )
        return found.first() is not None


def _rate_limited(code: int = _RATE_LIMIT) -> LastFmError:
    return LastFmError(LastFmErrorKind.UNAVAILABLE, code, Delivery.REJECTED)


# --- R0: sin permiso no se toca nada -----------------------------------------------------------------


async def test_r0_without_permit_pending_row_is_untouched_and_with_permit_goes_out_once(
    test_db_env, owner_engine, users, keyring, make_rig
):
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    [row_id] = await _rows(owner_engine, user_id, [_base()])
    rig = make_rig(generous=False)
    before = dict(await _fetch(owner_engine, row_id))

    assert await rig.sender.run_turn() is False
    assert await rig.sender.run_turn() is False

    assert dict(await _fetch(owner_engine, row_id)) == before  # ni `sending`, ni intento consumido
    assert before["state"] == "pending"
    assert rig.requests == []

    rig.clock.advance(100.0)
    assert await rig.sender.run_turn() is True
    assert len(rig.methods("track.scrobble")) == 1
    assert (await _fetch(owner_engine, row_id))["state"] == "accepted"

    rig.clock.advance(100.0)
    assert await rig.sender.run_turn() is False
    assert len(rig.methods("track.scrobble")) == 1  # no se duplica


# --- love (P1) ---------------------------------------------------------------------------------------


async def test_love_goes_out_only_with_permit(test_db_env, owner_engine, users, keyring, make_rig, loves):
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    track_id = await _queue_love(owner_engine, loves, user_id)
    rig = make_rig(lambda params: httpx.Response(200, json={}), generous=False)

    assert await rig.sender.run_turn() is False
    assert rig.requests == []
    assert await _love_queued(owner_engine, user_id, track_id)

    rig.clock.advance(100.0)
    assert await rig.sender.run_turn() is True
    assert len(rig.methods("track.love")) == 1
    assert not await _love_queued(owner_engine, user_id, track_id)


# --- 29: una sola sentencia abre el disyuntor y baja r -----------------------------------------------


@pytest.mark.parametrize(("start", "expected"), [(2.0, 1.0), (1.0, 0.5), (0.3, 0.2)])
async def test_a_29_on_a_real_row_opens_the_breaker_and_lowers_r_with_floor(
    test_db_env, owner_engine, users, keyring, make_rig, start, expected
):
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    await _rows(owner_engine, user_id, [_base()])
    await _set_state(owner_engine, rate=start, streak=7)
    rig = make_rig(_error_body(_RATE_LIMIT))

    assert await rig.sender.run_turn() is True

    state = await _state(owner_engine)
    assert state["rate_limited_until"] is not None
    assert state["consecutive_rate_limits"] == 1
    assert state["rate_per_second"] == pytest.approx(expected)
    assert state["success_streak"] == 0


async def test_a_29_seen_by_the_api_role_does_the_same(test_db_env, owner_engine):
    await _set_state(owner_engine, rate=1.0, streak=7)
    app_engine = create_app_engine(test_db_env)
    try:
        gate = LastFmGate(PostgresGateStore(app_engine), base_seconds=1.0, max_seconds=10.0, jitter=lambda: 0.0)
        await gate.record_auth_failure(_rate_limited())
    finally:
        await app_engine.dispose()

    state = await _state(owner_engine)
    assert state["rate_limited_until"] is not None
    assert state["consecutive_rate_limits"] == 1
    assert state["rate_per_second"] == pytest.approx(0.5)
    assert state["success_streak"] == 0


async def test_two_simultaneous_29s_from_api_and_worker_leave_a_coherent_row(
    test_db_env, owner_engine, worker_engine
):
    # Dos puertas, una por rol, sin pasar por el turno del sender: así los dos 29 chocan de verdad (con el
    # sender de por medio, si el de `api` llega antes el turno ve el disyuntor abierto y ya no envía).
    await _set_state(owner_engine, rate=2.0, streak=7)
    app_engine = create_app_engine(test_db_env)
    try:
        api_gate = LastFmGate(PostgresGateStore(app_engine), base_seconds=1.0, max_seconds=10.0, jitter=lambda: 0.0)
        worker_gate = LastFmGate(
            PostgresGateStore(worker_engine), base_seconds=1.0, max_seconds=10.0, jitter=lambda: 0.0
        )
        await asyncio.gather(
            worker_gate.record_auth_failure(_rate_limited()), api_gate.record_auth_failure(_rate_limited())
        )
        state = await _state(owner_engine)
        assert state["consecutive_rate_limits"] == 2  # ninguno pierde el incremento
        assert state["rate_per_second"] == pytest.approx(0.5)  # 2,0 · 0,5 · 0,5
        assert state["rate_limited_until"] is not None
        assert state["success_streak"] == 0

        for _ in range(4):
            await asyncio.gather(
                worker_gate.record_auth_failure(_rate_limited()), api_gate.record_auth_failure(_rate_limited())
            )
        assert (await _state(owner_engine))["consecutive_rate_limits"] == 10
    finally:
        await app_engine.dispose()


# --- disyuntor y parada ------------------------------------------------------------------------------


async def test_open_breaker_sends_neither_scrobbles_nor_loves(
    test_db_env, owner_engine, users, keyring, make_rig, loves
):
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    [row_id] = await _rows(owner_engine, user_id, [_base()])
    track_id = await _queue_love(owner_engine, loves, user_id)
    await _open_breaker(owner_engine, due_in_seconds=3600)
    rig = make_rig()  # generoso: el pacer daría permiso, lo corta la puerta
    before = dict(await _fetch(owner_engine, row_id))

    assert await rig.sender.run_turn() is False

    assert rig.requests == []
    assert dict(await _fetch(owner_engine, row_id)) == before
    assert await _love_queued(owner_engine, user_id, track_id)


async def test_breaker_probe_goes_out_without_a_token_and_closes_the_breaker(owner_engine, make_rig):
    await _open_breaker(owner_engine, due_in_seconds=-1)
    rig = make_rig(lambda params: httpx.Response(200, json={"error": _RATE_LIMIT, "message": "x"}), generous=False)
    async with rig.pacer.permit(Priority.P0) as granted:
        assert not granted  # sin fichas

    assert await rig.sender.run_turn() is True  # la sonda no pide permiso

    assert [params["method"] for params in rig.requests] == ["auth.getToken"]


async def test_breaker_probe_ok_closes_the_breaker_without_a_token(owner_engine, make_rig):
    await _open_breaker(owner_engine, due_in_seconds=-1)
    rig = make_rig(lambda params: httpx.Response(200, json={"token": "t"}), generous=False)

    assert await rig.sender.run_turn() is True

    state = await _state(owner_engine)
    assert state["rate_limited_until"] is None
    assert state["consecutive_rate_limits"] == 0


async def test_stopped_gate_sends_nothing(test_db_env, owner_engine, users, keyring, make_rig, loves):
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    [row_id] = await _rows(owner_engine, user_id, [_base()])
    track_id = await _queue_love(owner_engine, loves, user_id)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_instance_state SET stopped_at = now(), stop_reason = 'suspended' WHERE id = 1")
        )
    rig = make_rig()
    before = dict(await _fetch(owner_engine, row_id))

    assert await rig.sender.run_turn() is False

    assert rig.requests == []
    assert dict(await _fetch(owner_engine, row_id)) == before
    assert await _love_queued(owner_engine, user_id, track_id)


# --- éxitos ------------------------------------------------------------------------------------------


async def test_twenty_good_calls_raise_success_streak_once(test_db_env, owner_engine, users, keyring, make_rig):
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    rig = make_rig()
    base = _base()
    for index in range(20):
        await _rows(owner_engine, user_id, [base + timedelta(seconds=2 * index)])
        assert await rig.sender.run_turn() is True
        expected = 0 if index < 19 else 20
        assert (await _state(owner_engine))["success_streak"] == expected, f"tras la llamada {index + 1}"
    assert (await _state(owner_engine))["rate_per_second"] == pytest.approx(1.0)  # 300 éxitos para subir r


# --- el bucle no gira en vacío -----------------------------------------------------------------------


async def test_loop_without_permit_waits_idle_seconds_every_turn(
    test_db_env, owner_engine, users, keyring, make_rig
):
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    [row_id] = await _rows(owner_engine, user_id, [_base()])
    rig = make_rig(generous=False)
    stop_event = asyncio.Event()
    pauses: list[float] = []
    turns = 0

    async def counted_turn() -> bool:
        nonlocal turns
        turns += 1
        return await rig.sender.run_turn()

    async def pause(event: asyncio.Event, seconds: float) -> None:
        pauses.append(seconds)
        if len(pauses) == 5:
            event.set()

    await asyncio.wait_for(
        run_scrobble_sender_loop(
            stop_event, run_turn=counted_turn, idle_seconds=rig.sender.idle_seconds, pause=pause
        ),
        timeout=30,
    )

    assert pauses == [7.5] * 5  # una espera por turno: no gira
    assert turns == 5
    assert rig.requests == []
    assert (await _fetch(owner_engine, row_id))["state"] == "pending"


@pytest.mark.parametrize("status_and_body", [(500, None), (200, {"error": 29, "message": "x"})])
async def test_breaker_probe_cannot_repeat_in_a_tight_loop(owner_engine, make_rig, status_and_body):
    await _open_breaker(owner_engine, due_in_seconds=-1)
    status, body = status_and_body
    rig = make_rig(lambda params: httpx.Response(status, json=body))

    results = [await rig.sender.run_turn() for _ in range(6)]

    assert results == [True, False, False, False, False, False]  # la reserva mueve el plazo
    assert len(rig.methods("auth.getToken")) == 1


@pytest.mark.parametrize(
    ("probe_status", "probe_body", "row_state"),
    [
        (200, {"token": "t"}, "dropped"),  # la sonda sale bien: el 13 era de la llamada, la fila se descarta
        (500, None, "pending"),  # inconcluso: la fila espera NOT_SENT_DELAY
        (200, {"error": 13, "message": "x"}, "pending"),  # confirmado: parada `bad_signature` y fila en espera
    ],
)
async def test_signature_probe_after_a_13_cannot_repeat_in_a_tight_loop(
    test_db_env, owner_engine, users, keyring, make_rig, probe_status, probe_body, row_state
):
    user_id, _ = await _user(test_db_env, owner_engine, users, keyring)
    [row_id] = await _rows(owner_engine, user_id, [_base()])

    def respond(params: dict[str, str]) -> httpx.Response:
        if params["method"] == "auth.getToken":
            return httpx.Response(probe_status, json=probe_body)
        return httpx.Response(200, json={"error": 13, "message": "x"})

    rig = make_rig(respond)

    results = [await rig.sender.run_turn() for _ in range(6)]

    assert results == [True, False, False, False, False, False]
    assert len(rig.methods("track.scrobble")) == 1
    assert len(rig.methods("auth.getToken")) == 1
    assert (await _fetch(owner_engine, row_id))["state"] == row_state
