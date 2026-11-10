"""M24c-1b S2b-2a: hub de admin de la cola de descargas (spec m24c-downloads §1.4)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import pytest

from melora.acquisition.admin_queue import (
    AdminQueueSnapshot,
    QueueBrake,
    QueueStats,
    admin_queue_body,
)
from melora.acquisition.queue_pause import QueuePauseState
from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.admin_queue_hub import ADMIN_DOWNLOADS_QUEUE_CHANGED, AdminQueueHub
from melora.realtime.admin_queue_interest import AdminQueueInterest
from melora.realtime.hub import HubEvent, retry_delay

ADMIN = uuid.UUID(int=1)
OTHER_ADMIN = uuid.UUID(int=2)
SESSION_A = uuid.UUID(int=11)
SESSION_B = uuid.UUID(int=12)
BASE_TIME = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)

_real_sleep = asyncio.sleep


def _snapshot(*, queued: int = 0, seconds: int = 0) -> AdminQueueSnapshot:
    return AdminQueueSnapshot(
        stats=QueueStats(downloading=0, queued=queued, failed=0, retryable_failed=0),
        accounts=[],
        pause=QueuePauseState(paused_at=None, paused_by=None),
        brake=QueueBrake(state="none", reason=None, until=None),
        max_parallel_jobs=2,
        generated_at=BASE_TIME + timedelta(seconds=seconds),
    )


async def _settle() -> None:
    for _ in range(30):
        await _real_sleep(0)


class _World:
    """Reloj, espera, lectura y entrega falsos; la espera avanza el reloj sin esperar de verdad."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []
        self.read_count = 0
        self.snapshots: list[AdminQueueSnapshot | Exception] = [_snapshot()]
        self.deliveries: list[tuple[uuid.UUID, uuid.UUID, HubEvent]] = []
        self.interest = AdminQueueInterest()
        self.during_read: Callable[[], None] | None = None
        self.failing_sessions: set[uuid.UUID] = set()

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        await _real_sleep(0)

    async def read(self) -> AdminQueueSnapshot:
        self.read_count += 1
        if self.during_read is not None:
            await _real_sleep(0)
            self.during_read()
        item = self.snapshots[min(self.read_count, len(self.snapshots)) - 1]
        if isinstance(item, Exception):
            raise item
        return item

    def deliver(self, session_id: uuid.UUID, user_id: uuid.UUID, event: HubEvent) -> None:
        if session_id in self.failing_sessions:
            raise RuntimeError("stream roto")
        self.deliveries.append((session_id, user_id, event))


@pytest.fixture
async def world() -> AsyncIterator[tuple[_World, Callable[[], AdminQueueHub]]]:
    state = _World()
    hubs: list[AdminQueueHub] = []

    def make() -> AdminQueueHub:
        hub = AdminQueueHub(
            state.read,
            state.interest,
            state.deliver,
            clock=state.clock,
            sleep=state.sleep,
            jitter=lambda: 0.0,
        )
        hubs.append(hub)
        return hub

    yield state, make
    tasks = [hub.cancel() for hub in hubs]
    await asyncio.gather(*tasks, return_exceptions=True)
    assert all(task.done() for task in tasks)


async def test_event_carries_the_get_body_to_the_registered_sessions(world) -> None:
    state, make = world
    state.interest.register(SESSION_A, ADMIN)
    state.interest.register(SESSION_B, OTHER_ADMIN)
    hub = make()

    hub.mark_dirty()
    await _settle()

    assert {(session, user) for session, user, _ in state.deliveries} == {
        (SESSION_A, ADMIN),
        (SESSION_B, OTHER_ADMIN),
    }
    for _, _, event in state.deliveries:
        assert event.type == ADMIN_DOWNLOADS_QUEUE_CHANGED == "admin.downloads_queue.changed"
        assert event.data == admin_queue_body(state.snapshots[0])


async def test_recipients_are_taken_after_the_read(world) -> None:
    # Un `forget_user` que llega durante la lectura debe surtir efecto (invariante a).
    state, make = world
    state.interest.register(SESSION_A, ADMIN)
    state.interest.register(SESSION_B, OTHER_ADMIN)
    state.during_read = lambda: state.interest.forget_user(ADMIN)
    hub = make()

    hub.mark_dirty()
    await _settle()

    assert [(session, user) for session, user, _ in state.deliveries] == [(SESSION_B, OTHER_ADMIN)]


async def test_without_interest_nothing_is_read_and_the_hub_stays_clean(world) -> None:
    # Invariante b.
    state, make = world
    hub = make()

    hub.mark_dirty()
    await _settle()

    assert state.read_count == 0
    assert state.deliveries == []
    state.interest.register(SESSION_A, ADMIN)
    hub.mark_dirty()
    await _settle()
    assert state.read_count == 1
    assert len(state.deliveries) == 1


async def test_at_most_one_read_per_second_and_a_final_read_is_not_lost(world) -> None:
    # Invariante c.
    state, make = world
    state.interest.register(SESSION_A, ADMIN)
    state.snapshots = [_snapshot(queued=1), _snapshot(queued=2)]
    hub = make()

    hub.mark_dirty()
    hub.mark_dirty()
    await _settle()
    assert state.read_count == 1

    state.now += 0.3
    hub.mark_dirty()
    await _settle()

    assert state.read_count == 2
    assert state.sleeps == [pytest.approx(0.7)]
    assert len(state.deliveries) == 2


async def test_only_sends_when_the_body_changed_ignoring_generated_at(world) -> None:
    # Invariante d.
    state, make = world
    state.interest.register(SESSION_A, ADMIN)
    state.snapshots = [_snapshot(queued=1, seconds=0), _snapshot(queued=1, seconds=5), _snapshot(queued=2, seconds=9)]
    hub = make()

    for _ in range(3):
        hub.mark_dirty()
        await _settle()

    assert state.read_count == 3
    assert [event.data["generated_at"] for _, _, event in state.deliveries] == [
        (BASE_TIME).isoformat(),
        (BASE_TIME + timedelta(seconds=9)).isoformat(),
    ]


async def test_failed_read_keeps_the_task_alive_and_retries_with_backoff(world) -> None:
    # Invariante e.
    state, make = world
    state.interest.register(SESSION_A, ADMIN)
    state.snapshots = [DatabaseUnavailableError("down"), RuntimeError("boom"), _snapshot(queued=3)]
    hub = make()

    hub.mark_dirty()
    await _settle()

    assert state.read_count == 3
    assert state.sleeps[:2] == [retry_delay(1, lambda: 0.0), retry_delay(2, lambda: 0.0)]
    assert len(state.deliveries) == 1
    assert not hub._task.done()


async def test_a_failing_delivery_does_not_starve_the_others_nor_kill_the_task(world) -> None:
    state, make = world
    state.interest.register(SESSION_A, ADMIN)
    state.interest.register(SESSION_B, OTHER_ADMIN)
    state.failing_sessions = {SESSION_A}
    state.snapshots = [_snapshot(queued=1), _snapshot(queued=2)]
    hub = make()

    hub.mark_dirty()
    await _settle()
    assert [session for session, _, _ in state.deliveries] == [SESSION_B]
    assert not hub._task.done()

    hub.mark_dirty()
    await _settle()

    assert state.read_count == 2
    assert [session for session, _, _ in state.deliveries] == [SESSION_B, SESSION_B]
    assert not hub._task.done()


async def test_a_mark_arriving_during_the_read_produces_another_read(world) -> None:
    state, make = world
    state.interest.register(SESSION_A, ADMIN)
    state.snapshots = [_snapshot(queued=1), _snapshot(queued=2)]
    hub = make()
    marks: list[None] = []

    def mark_once() -> None:
        if not marks:
            marks.append(None)
            hub.mark_dirty()

    state.during_read = mark_once
    hub.mark_dirty()
    await _settle()

    assert state.read_count == 2
    assert len(state.deliveries) == 2


async def test_last_sent_is_forgotten_when_interest_lapses(world) -> None:
    # X enviado, caduca el interés, la cola cambia y vuelve a X: el admin que vuelve debe recibir X.
    state, make = world
    state.interest.register(SESSION_A, ADMIN)
    state.snapshots = [_snapshot(queued=1), _snapshot(queued=1)]
    hub = make()
    hub.mark_dirty()
    await _settle()
    assert len(state.deliveries) == 1

    state.interest.forget_user(ADMIN)
    hub.mark_dirty()
    await _settle()
    assert state.read_count == 1

    state.interest.register(SESSION_A, ADMIN)
    hub.mark_dirty()
    await _settle()

    assert state.read_count == 2
    assert len(state.deliveries) == 2
