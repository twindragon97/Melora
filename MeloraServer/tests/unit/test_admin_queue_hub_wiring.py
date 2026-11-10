"""M24c-1b S2b-2b: el hub de admin cableado en `HubRegistry` y en el ciclo de vida."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from unittest.mock import MagicMock

from melora.acquisition.admin_queue import AdminQueueSnapshot, QueueBrake, QueueStats
from melora.acquisition.queue_pause import QueuePauseState
from melora.realtime.admin_queue_hub import ADMIN_DOWNLOADS_QUEUE_CHANGED
from melora.realtime.admin_queue_interest import AdminQueueInterest
from melora.realtime.hub import DownloadsReading, HubEvent, HubRegistry
from melora.realtime.lifecycle import build_realtime_runtime, start_realtime

USER_A = uuid.UUID(int=1)
USER_B = uuid.UUID(int=2)
SESSION_X = uuid.UUID(int=11)

_real_sleep = asyncio.sleep


async def _settle() -> None:
    for _ in range(30):
        await _real_sleep(0)


class _FakeReader:
    """Lector de descargas del hub de usuario: una foto vacía y fija."""

    async def read_user(self, user_id, *, previous_rows, previous_bulk_ids) -> DownloadsReading:
        return DownloadsReading(
            version=1, rows={}, summary={}, bulks={}, live_bulk_ids=frozenset(), removed_row_states={}
        )

    async def read_versions(self, user_ids):
        return {user_id: 1 for user_id in user_ids}


class _Stream:
    def __init__(self) -> None:
        self.events: list[HubEvent] = []

    def deliver(self, event: HubEvent) -> None:
        self.events.append(event)

    def admin_events(self) -> list[HubEvent]:
        return [event for event in self.events if event.type == ADMIN_DOWNLOADS_QUEUE_CHANGED]


class _AdminQueue:
    def __init__(self) -> None:
        self.read_count = 0

    async def read(self) -> AdminQueueSnapshot:
        self.read_count += 1
        return AdminQueueSnapshot(
            stats=QueueStats(downloading=0, queued=1, failed=0, retryable_failed=0),
            accounts=[],
            pause=QueuePauseState(paused_at=None, paused_by=None),
            brake=QueueBrake(state="none", reason=None, until=None),
            max_parallel_jobs=2,
            generated_at=datetime(2026, 11, 10, 12, 0, tzinfo=UTC),
        )


def _registry(queue: _AdminQueue) -> tuple[HubRegistry, AdminQueueInterest]:
    interest = AdminQueueInterest()
    registry = HubRegistry(
        reader=_FakeReader(),  # type: ignore[arg-type]
        admin_queue_interest=interest,
        admin_queue_read=queue.read,
    )
    return registry, interest


async def test_the_event_only_reaches_streams_of_the_annotated_user() -> None:
    queue = _AdminQueue()
    registry, interest = _registry(queue)
    stream_of_a, stream_of_b = _Stream(), _Stream()
    await registry.subscribe(USER_A, stream_of_a, session_id=SESSION_X)
    # Forzado: otro usuario con un stream en la misma sesión (no ocurre con sesiones reales).
    await registry.subscribe(USER_B, stream_of_b, session_id=SESSION_X)
    interest.register(SESSION_X, USER_A)

    registry.notify_scheduler_changed()
    await _settle()

    assert len(stream_of_a.admin_events()) == 1
    assert stream_of_b.admin_events() == []
    await registry.shutdown()


async def test_a_session_without_streams_receives_nothing_and_does_not_fail() -> None:
    queue = _AdminQueue()
    registry, interest = _registry(queue)
    interest.register(SESSION_X, USER_A)

    registry.notify_scheduler_changed()
    await _settle()

    assert queue.read_count == 1
    await registry.shutdown()


async def test_scheduler_and_downloads_notices_mark_the_admin_hub_without_user_hubs() -> None:
    queue = _AdminQueue()
    registry, interest = _registry(queue)
    interest.register(SESSION_X, USER_A)
    assert len(registry) == 0

    registry.notify_scheduler_changed()
    await _settle()
    assert queue.read_count == 1

    # Un segundo aviso del otro tipo: el cuerpo no cambia, pero la lectura ocurre.
    registry._admin_hub._min_interval_seconds = 0.0  # type: ignore[union-attr]
    registry.notify_downloads_changed()
    await _settle()
    assert queue.read_count == 2
    await registry.shutdown()


async def test_shutdown_cancels_and_awaits_the_admin_hub_task() -> None:
    queue = _AdminQueue()
    registry, interest = _registry(queue)
    interest.register(SESSION_X, USER_A)
    registry.notify_scheduler_changed()
    await _settle()
    task = registry._admin_hub._task  # type: ignore[union-attr]
    assert not task.done()

    await registry.shutdown()

    assert task.done()
    assert task.cancelled()


async def test_after_shutdown_a_late_notice_does_not_recreate_the_admin_hub() -> None:
    queue = _AdminQueue()
    registry, interest = _registry(queue)
    await registry.shutdown()
    interest.register(SESSION_X, USER_A)

    registry.notify_scheduler_changed()
    await _settle()

    assert registry._admin_hub is None
    assert queue.read_count == 0


def test_a_notice_outside_an_event_loop_does_not_create_the_hub() -> None:
    queue = _AdminQueue()
    registry, interest = _registry(queue)
    interest.register(SESSION_X, USER_A)

    registry.notify_scheduler_changed()

    assert registry._admin_hub is None


async def test_with_realtime_disabled_nothing_is_created_or_read() -> None:
    runtime = build_realtime_runtime(
        settings=MagicMock(),
        engine=MagicMock(),
        enabled=False,
        build_reader=lambda _cache: _FakeReader(),  # type: ignore[arg-type,return-value]
    )
    assert runtime.hubs is not None
    runtime.admin_queue_interest.register(SESSION_X, USER_A)

    tasks = start_realtime(runtime)
    await _settle()

    assert tasks == []
    assert runtime.hubs._admin_hub is None
    assert runtime.hubs.admin_queue_read is not None
