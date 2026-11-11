"""M24c-4 S5c: hub de admin de la ficha de una cuenta (spec m24c-downloads §4.3)."""

from __future__ import annotations

import asyncio
import copy
import uuid
from collections.abc import AsyncIterator, Callable

import pytest

from melora.realtime.admin_account_hub import ADMIN_DOWNLOADS_ACCOUNT_CHANGED, AdminAccountHub
from melora.realtime.admin_account_interest import AdminAccountInterest
from melora.realtime.hub import HubEvent

ADMIN = uuid.UUID(int=1)
OTHER_ADMIN = uuid.UUID(int=2)
JOEL = uuid.UUID(int=21)
MARTA = uuid.UUID(int=22)
SESSION_A = uuid.UUID(int=11)
SESSION_B = uuid.UUID(int=12)
SESSION_C = uuid.UUID(int=13)

_real_sleep = asyncio.sleep


def _body(account: uuid.UUID, *, title: str = "Thunderstruck", done: int = 0, at: str = "t0", url: str = "u0") -> dict:
    return {
        "account": {"user_id": str(account), "display_name": "x", "username": "x"},
        "jobs": [
            {
                "job_id": "j1",
                "title": title,
                "artwork": {"artwork_id": "a1", "state": "ready", "blurhash": "b", "inherited": "none",
                            "url": url, "expires_at": at},
                "state": "downloading",
                "progress": {"bytes_done": done, "bytes_total": None},
                "prioritised": False,
            }
        ],
        "generated_at": at,
    }


async def _settle() -> None:
    for _ in range(30):
        await _real_sleep(0)


class _World:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []
        self.reads: list[uuid.UUID] = []
        self.bodies: dict[uuid.UUID, dict | None | Exception] = {JOEL: _body(JOEL), MARTA: _body(MARTA)}
        self.deliveries: list[tuple[uuid.UUID, uuid.UUID, HubEvent]] = []
        self.interest = AdminAccountInterest()

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        await _real_sleep(0)

    async def read(self, account_id: uuid.UUID) -> dict | None:
        self.reads.append(account_id)
        item = self.bodies[account_id]
        if isinstance(item, Exception):
            raise item
        return copy.deepcopy(item)

    def deliver(self, session_id: uuid.UUID, user_id: uuid.UUID, event: HubEvent) -> None:
        self.deliveries.append((session_id, user_id, event))

    def sessions_got(self) -> list[uuid.UUID]:
        return [session for session, _, _ in self.deliveries]


@pytest.fixture
async def world() -> AsyncIterator[tuple[_World, Callable[[], AdminAccountHub]]]:
    state = _World()
    hubs: list[AdminAccountHub] = []

    def make() -> AdminAccountHub:
        hub = AdminAccountHub(
            state.read, state.interest, state.deliver,
            clock=state.clock, sleep=state.sleep, jitter=lambda: 0.0,
        )
        hubs.append(hub)
        return hub

    yield state, make
    tasks = [hub.cancel() for hub in hubs]
    await asyncio.gather(*tasks, return_exceptions=True)


async def test_a_session_only_receives_the_body_of_the_account_it_watches(world) -> None:
    state, make = world
    hub = make()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    state.interest.register(SESSION_B, OTHER_ADMIN, MARTA)

    hub.mark_dirty()
    await _settle()

    by_session = {session: event for session, _, event in state.deliveries}
    assert set(by_session) == {SESSION_A, SESSION_B}
    assert by_session[SESSION_A].type == ADMIN_DOWNLOADS_ACCOUNT_CHANGED
    assert by_session[SESSION_A].data["account"]["user_id"] == str(JOEL)
    assert by_session[SESSION_B].data["account"]["user_id"] == str(MARTA)


async def test_one_read_per_watched_account_and_none_without_interest(world) -> None:
    state, make = world
    hub = make()
    hub.mark_dirty()
    await _settle()
    assert state.reads == []

    state.interest.register(SESSION_A, ADMIN, JOEL)
    state.interest.register(SESSION_B, OTHER_ADMIN, JOEL)
    state.interest.register(SESSION_C, ADMIN, MARTA)
    hub.mark_dirty()
    await _settle()

    assert sorted(state.reads) == sorted([JOEL, MARTA])


async def test_an_unchanged_body_is_not_repeated_but_a_change_is_sent(world) -> None:
    state, make = world
    hub = make()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    hub.mark_dirty()
    await _settle()
    assert len(state.deliveries) == 1

    hub.mark_dirty()
    await _settle()
    assert len(state.deliveries) == 1

    state.bodies[JOEL] = _body(JOEL, title="Otra")
    hub.mark_dirty()
    await _settle()
    assert len(state.deliveries) == 2


async def test_progress_signature_and_read_time_do_not_count_as_a_change(world) -> None:
    state, make = world
    hub = make()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    hub.mark_dirty()
    await _settle()

    state.bodies[JOEL] = _body(JOEL, done=5000, at="t9", url="u9")
    hub.mark_dirty()
    await _settle()

    assert len(state.deliveries) == 1


async def test_last_sent_is_per_account(world) -> None:
    state, make = world
    hub = make()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    state.interest.register(SESSION_B, OTHER_ADMIN, MARTA)
    hub.mark_dirty()
    await _settle()
    assert len(state.deliveries) == 2

    state.bodies[MARTA] = _body(MARTA, title="Otra")
    hub.mark_dirty()
    await _settle()

    assert state.sessions_got() == [SESSION_A, SESSION_B, SESSION_B]


async def test_a_session_noted_later_receives_the_current_body_once(world) -> None:
    state, make = world
    hub = make()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    hub.mark_dirty()
    await _settle()

    state.interest.register(SESSION_B, OTHER_ADMIN, JOEL)
    hub.mark_dirty()
    await _settle()
    assert state.sessions_got() == [SESSION_A, SESSION_B]

    hub.mark_dirty()
    await _settle()
    assert state.sessions_got() == [SESSION_A, SESSION_B]


async def test_last_sent_is_forgotten_when_nobody_watches_the_account(world) -> None:
    state, make = world
    hub = make()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    hub.mark_dirty()
    await _settle()

    state.interest.forget_session(SESSION_A)
    hub.mark_dirty()
    await _settle()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    hub.mark_dirty()
    await _settle()

    assert state.sessions_got() == [SESSION_A, SESSION_A]


async def test_reads_are_spaced_by_the_minimum_interval(world) -> None:
    state, make = world
    hub = make()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    hub.mark_dirty()
    await _settle()
    hub.mark_dirty()
    await _settle()

    assert state.sleeps and state.sleeps[0] == pytest.approx(1.0)


async def test_a_failed_read_is_retried_and_a_missing_account_sends_nothing(world) -> None:
    state, make = world
    hub = make()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    state.bodies[JOEL] = RuntimeError("db")
    hub.mark_dirty()
    await _settle()
    assert state.deliveries == []

    state.bodies[JOEL] = None
    hub.mark_dirty()
    await _settle()
    assert state.deliveries == []
    assert state.reads.count(JOEL) >= 2


async def test_a_failing_recipient_does_not_starve_the_others(world) -> None:
    state, make = world
    failing = {SESSION_A}
    original = state.deliver

    def deliver(session_id, user_id, event) -> None:
        if session_id in failing:
            raise RuntimeError("stream roto")
        original(session_id, user_id, event)

    hub = AdminAccountHub(
        state.read, state.interest, deliver, clock=state.clock, sleep=state.sleep, jitter=lambda: 0.0
    )
    state.interest.register(SESSION_A, ADMIN, JOEL)
    state.interest.register(SESSION_B, OTHER_ADMIN, JOEL)
    hub.mark_dirty()
    await _settle()
    await asyncio.gather(hub.cancel(), return_exceptions=True)

    assert state.sessions_got() == [SESSION_B]


def _notice(job_id: str = "j1", attempt: int = 1, seq: int = 5):
    from melora.acquisition.models import JobPhase
    from melora.realtime.listener import ProgressNotice

    return ProgressNotice(
        job_id=job_id, attempt_no=attempt, seq=seq, bytes_done=10, bytes_total=100, phase=JobPhase.FETCHING
    )


async def _watching_joel_and_marta(state, make):
    hub = make()
    state.interest.register(SESSION_A, ADMIN, JOEL)
    state.interest.register(SESSION_B, OTHER_ADMIN, MARTA)
    state.bodies[MARTA]["jobs"][0]["job_id"] = "j2"
    hub.mark_dirty()
    await _settle()
    state.deliveries.clear()
    return hub


async def test_progress_goes_only_to_sessions_watching_an_account_that_has_the_job(world) -> None:
    state, make = world
    hub = await _watching_joel_and_marta(state, make)

    hub.notify_progress(_notice("j1"))

    assert state.sessions_got() == [SESSION_A]
    event = state.deliveries[0][2]
    assert event.type == "admin.download.progress"
    assert event.data == {
        "job_id": "j1", "attempt": 1, "seq": 5, "bytes_done": 10, "bytes_total": 100, "phase": "fetching"
    }
    assert "version" not in event.data


async def test_progress_of_a_queued_job_in_the_snapshot_or_unknown_job_goes_nowhere(world) -> None:
    state, make = world
    state.bodies[JOEL]["jobs"][0]["state"] = "queued"
    hub = await _watching_joel_and_marta(state, make)

    hub.notify_progress(_notice("j1"))
    hub.notify_progress(_notice("nope"))

    assert state.deliveries == []


async def test_progress_without_interest_goes_nowhere(world) -> None:
    state, make = world
    hub = make()
    hub.notify_progress(_notice("j1"))
    assert state.deliveries == []


class _GatedRead:
    """Una lectura que espera a que el test la suelte; el reloj del registro es falso."""

    def __init__(self) -> None:
        self.t = 100.0
        self.interest = AdminAccountInterest(clock=lambda: self.t)
        self.gate = asyncio.Event()
        self.deliveries: list[tuple[uuid.UUID, HubEvent]] = []
        self.hub = AdminAccountHub(
            self.read, self.interest, lambda s, _u, e: self.deliveries.append((s, e)),
            sleep=lambda _s: _real_sleep(0), jitter=lambda: 0.0,
        )

    async def read(self, account_id: uuid.UUID) -> dict:
        body = _body(account_id, title="viejo")
        await self.gate.wait()
        return body

    def got(self) -> list[uuid.UUID]:
        return [s for s, _ in self.deliveries]


async def test_a_session_noted_during_the_read_does_not_get_the_older_photo() -> None:
    w = _GatedRead()
    try:
        w.interest.register(SESSION_A, ADMIN, JOEL)  # antes de la lectura
        w.t = 101.0
        w.hub.mark_dirty()
        await _settle()  # la lectura empieza y queda esperando
        w.t = 102.0
        w.interest.register(SESSION_B, OTHER_ADMIN, JOEL)  # durante la lectura
        w.gate.set()
        await _settle()
        assert w.got() == [SESSION_A]
    finally:
        await asyncio.gather(w.hub.cancel(), return_exceptions=True)


async def test_a_session_noted_before_the_read_still_gets_the_first_photo() -> None:
    w = _GatedRead()
    try:
        w.interest.register(SESSION_A, ADMIN, JOEL)
        w.interest.register(SESSION_B, OTHER_ADMIN, JOEL)
        w.t = 101.0
        w.hub.mark_dirty()
        await _settle()
        w.gate.set()
        await _settle()
        assert sorted(w.got()) == [SESSION_A, SESSION_B]
    finally:
        await asyncio.gather(w.hub.cancel(), return_exceptions=True)


async def test_a_clock_tie_does_not_make_a_session_late_nor_early() -> None:
    # Con el reloj congelado (empate total) el orden lo dan las anotaciones, no el instante.
    w = _GatedRead()
    try:
        w.interest.register(SESSION_A, ADMIN, JOEL)
        w.hub.mark_dirty()
        await _settle()  # la lectura empieza con A ya anotada
        w.interest.register(SESSION_B, OTHER_ADMIN, JOEL)  # mismo instante, pero después
        w.gate.set()
        await _settle()
        assert w.got() == [SESSION_A]
        w.hub.mark_dirty()  # el on_noted de B: su lectura empieza con B ya anotada
        await _settle()
        assert w.got() == [SESSION_A, SESSION_B]
    finally:
        await asyncio.gather(w.hub.cancel(), return_exceptions=True)


async def test_the_next_read_serves_the_session_that_was_noted_during_the_previous_one() -> None:
    w = _GatedRead()
    try:
        w.interest.register(SESSION_A, ADMIN, JOEL)
        w.t = 101.0
        w.hub.mark_dirty()
        await _settle()
        w.t = 102.0
        w.interest.register(SESSION_B, OTHER_ADMIN, JOEL)
        w.hub.mark_dirty()  # el on_noted del GET de B
        w.gate.set()
        await _settle()
        # B no recibió la foto vieja; la lectura siguiente (mismo cuerpo) sí se la envía, y A no repite.
        assert w.got() == [SESSION_A, SESSION_B]
    finally:
        await asyncio.gather(w.hub.cancel(), return_exceptions=True)
