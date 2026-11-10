"""M24c-1b S2b-3b: los avisos `melora_scheduler` se agrupan antes de marcar sucios los hubs de usuario."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from melora.realtime.hub import SCHEDULER_COALESCE_SECONDS, HubRegistry

_real_sleep = asyncio.sleep
USER = uuid.UUID(int=1)


async def _settle() -> None:
    for _ in range(30):
        await _real_sleep(0)


class _FakeTime:
    """Reloj y espera falsos: dormir adelanta el reloj y anota cuánto se pidió."""

    def __init__(self) -> None:
        self.now = 0.0
        self.delays: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.delays.append(delay)
        self.now += delay
        await _real_sleep(0)


class _FakeHub:
    def __init__(self) -> None:
        self.marks = 0

    def mark_dirty(self) -> None:
        self.marks += 1

    def cancel(self) -> "asyncio.Task[None]":
        async def done() -> None:
            return None

        return asyncio.create_task(done())


def _registry(fake_time: _FakeTime, **kwargs: Any) -> HubRegistry:
    return HubRegistry(
        reader=None,  # type: ignore[arg-type]
        clock=fake_time.clock,
        sleep=fake_time.sleep,
        **kwargs,
    )


async def test_three_notices_mark_once_and_a_later_one_marks_again_when_the_window_ends() -> None:
    fake_time = _FakeTime()
    registry = _registry(fake_time)
    hub = _FakeHub()
    registry._hubs[USER] = hub  # type: ignore[assignment]

    registry.notify_scheduler_changed()
    registry.notify_scheduler_changed()
    registry.notify_scheduler_changed()
    await _settle()
    assert hub.marks == 1
    assert registry.scheduler_notices == 3

    fake_time.now = 0.3
    registry.notify_scheduler_changed()
    await _settle()

    assert hub.marks == 2
    assert fake_time.delays == [pytest.approx(SCHEDULER_COALESCE_SECONDS - 0.3)]
    assert registry._scheduler_coalescer is None


async def test_without_user_hubs_no_task_is_created_but_the_admin_hub_is_marked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_marks: list[None] = []
    monkeypatch.setattr(HubRegistry, "_mark_admin_queue_dirty", lambda self: admin_marks.append(None))
    registry = _registry(_FakeTime())

    registry.notify_scheduler_changed()
    await _settle()

    assert registry._scheduler_coalescer is None
    assert admin_marks == [None]
    assert registry.scheduler_notices == 1


async def test_shutdown_cancels_and_awaits_the_coalescer() -> None:
    fake_time = _FakeTime()
    registry = _registry(fake_time)
    registry._hubs[USER] = _FakeHub()  # type: ignore[assignment]
    registry._last_scheduler_mark_at = 0.0

    blocker = asyncio.Event()

    async def blocked_sleep(delay: float) -> None:
        await blocker.wait()

    registry.sleep = blocked_sleep
    registry.notify_scheduler_changed()
    await _settle()
    task = registry._scheduler_coalescer
    assert task is not None
    assert not task.done()

    await registry.shutdown()

    assert task.done()
    assert registry._scheduler_coalescer is None


async def test_a_notice_arriving_while_the_coalescer_sleeps_gives_one_mark_at_the_window_end() -> None:
    fake_time = _FakeTime()
    registry = _registry(fake_time)
    hub = _FakeHub()
    registry._hubs[USER] = hub  # type: ignore[assignment]
    registry._last_scheduler_mark_at = 0.0
    release = asyncio.Event()

    async def held_sleep(delay: float) -> None:
        await release.wait()

    registry.sleep = held_sleep
    registry.notify_scheduler_changed()
    await _settle()
    assert hub.marks == 0

    registry.notify_scheduler_changed()
    await _settle()
    assert hub.marks == 0

    release.set()
    await _settle()

    assert hub.marks == 1
    assert registry.scheduler_notices == 2
