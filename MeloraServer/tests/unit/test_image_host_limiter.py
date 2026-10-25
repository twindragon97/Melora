"""Pruebas del `ImageHostLimiter` (m27-artwork [DA-5], S4b1), con reloj inyectado."""

from __future__ import annotations

import asyncio

import pytest

from melora.media.image_host_limiter import (
    BRAKE_BASE_SECONDS,
    BRAKE_CAP_SECONDS,
    COVER_SLOTS,
    THUMBNAIL_SLOTS,
    ImageHostBrakedError,
    ImageHostLimiter,
    ImageSlot,
    ImageSlotClass,
)

HOST = "lh3.googleusercontent.com"
OTHER_HOST = "yt3.googleusercontent.com"
PACE = 1 / 20


class FakeTime:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _limiter(fake: FakeTime) -> ImageHostLimiter:
    return ImageHostLimiter(clock=fake.clock, sleep=fake.sleep)


def _take(limiter: ImageHostLimiter, fake: FakeTime, slot_class: ImageSlotClass) -> ImageSlot:
    fake.now += PACE
    slot = limiter.try_acquire(slot_class, HOST)
    assert slot is not None
    return slot


async def _let_waiters_run() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def test_thumbnail_and_cover_slots_are_separate_pools() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    thumbnails = [_take(limiter, fake, ImageSlotClass.THUMBNAIL) for _ in range(THUMBNAIL_SLOTS)]
    covers = [_take(limiter, fake, ImageSlotClass.COVER) for _ in range(COVER_SLOTS)]

    fake.now += PACE
    assert limiter.try_acquire(ImageSlotClass.THUMBNAIL, HOST) is None
    assert limiter.try_acquire(ImageSlotClass.COVER, HOST) is None
    assert THUMBNAIL_SLOTS + COVER_SLOTS == 12

    # Liberar una portada no abre huecos de miniatura: los grupos no se prestan.
    covers[0].release()
    assert limiter.has_slot_now(ImageSlotClass.COVER, HOST)
    assert not limiter.has_slot_now(ImageSlotClass.THUMBNAIL, HOST)
    thumbnails[0].release()
    assert limiter.has_slot_now(ImageSlotClass.THUMBNAIL, HOST)


def test_release_is_idempotent() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    slot = _take(limiter, fake, ImageSlotClass.COVER)
    slot.release()
    slot.release()
    for _ in range(COVER_SLOTS):
        _take(limiter, fake, ImageSlotClass.COVER)
    fake.now += PACE
    assert limiter.try_acquire(ImageSlotClass.COVER, HOST) is None


def test_pacing_allows_twenty_requests_per_second() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    first = limiter.try_acquire(ImageSlotClass.THUMBNAIL, HOST)
    assert first is not None
    first.release()

    assert not limiter.has_slot_now(ImageSlotClass.THUMBNAIL, HOST)
    assert limiter.try_acquire(ImageSlotClass.THUMBNAIL, HOST) is None
    fake.now += PACE - 0.001
    assert limiter.try_acquire(ImageSlotClass.THUMBNAIL, HOST) is None
    fake.now += 0.001
    assert limiter.try_acquire(ImageSlotClass.THUMBNAIL, HOST) is not None


async def test_acquire_spaces_a_burst_at_the_pace() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    started_at = fake.now
    for _ in range(5):
        slot = await limiter.acquire(ImageSlotClass.THUMBNAIL, HOST)
        slot.release()
    assert fake.now - started_at == pytest.approx(4 * PACE)
    assert fake.sleeps == [pytest.approx(PACE)] * 4


def test_brake_engages_doubles_caps_and_releases() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)

    limiter.report_throttled(HOST)
    assert not limiter.has_slot_now(ImageSlotClass.COVER, HOST)
    assert limiter.try_acquire(ImageSlotClass.COVER, HOST) is None
    assert limiter.has_slot_now(ImageSlotClass.COVER, OTHER_HOST)

    fake.now += BRAKE_BASE_SECONDS - 1
    assert not limiter.has_slot_now(ImageSlotClass.COVER, HOST)
    fake.now += 1
    assert limiter.has_slot_now(ImageSlotClass.COVER, HOST)

    limiter.report_throttled(HOST)
    fake.now += 2 * BRAKE_BASE_SECONDS - 1
    assert not limiter.has_slot_now(ImageSlotClass.COVER, HOST)
    fake.now += 1
    assert limiter.has_slot_now(ImageSlotClass.COVER, HOST)

    for _ in range(10):
        limiter.report_throttled(HOST)
    fake.now += BRAKE_CAP_SECONDS - 1
    assert not limiter.has_slot_now(ImageSlotClass.COVER, HOST)
    fake.now += 1
    assert limiter.has_slot_now(ImageSlotClass.COVER, HOST)


def test_success_after_the_brake_resets_the_escalation() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    limiter.report_throttled(HOST)
    fake.now += BRAKE_BASE_SECONDS
    limiter.report_throttled(HOST)
    fake.now += 2 * BRAKE_BASE_SECONDS
    limiter.report_success(HOST)

    limiter.report_throttled(HOST)
    fake.now += BRAKE_BASE_SECONDS
    assert limiter.has_slot_now(ImageSlotClass.COVER, HOST)


def test_success_does_not_lift_a_live_brake() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    limiter.report_throttled(HOST)
    limiter.report_success(HOST)
    assert not limiter.has_slot_now(ImageSlotClass.COVER, HOST)


async def test_acquire_on_a_braked_host_raises_without_waiting() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    limiter.report_throttled(HOST)
    with pytest.raises(ImageHostBrakedError) as raised:
        await limiter.acquire(ImageSlotClass.THUMBNAIL, HOST)
    assert raised.value.retry_after_seconds == BRAKE_BASE_SECONDS
    assert fake.sleeps == []


def test_slot_now_is_false_when_saturated_and_never_waits() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    for _ in range(COVER_SLOTS):
        _take(limiter, fake, ImageSlotClass.COVER)
    fake.now += PACE
    before = fake.now
    assert not limiter.has_slot_now(ImageSlotClass.COVER, HOST)
    assert limiter.try_acquire(ImageSlotClass.COVER, HOST) is None
    assert fake.now == before
    assert fake.sleeps == []


async def test_acquire_waits_for_a_free_slot_and_wakes_on_release() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    held = [_take(limiter, fake, ImageSlotClass.COVER) for _ in range(COVER_SLOTS)]

    waiter = asyncio.create_task(limiter.acquire(ImageSlotClass.COVER, HOST))
    await _let_waiters_run()
    assert not waiter.done()

    held[0].release()
    slot = await asyncio.wait_for(waiter, timeout=1)
    assert isinstance(slot, ImageSlot)


async def test_cancelling_during_the_pacing_wait_releases_the_slot() -> None:
    fake = FakeTime()
    blocked = asyncio.Event()

    async def blocked_sleep(seconds: float) -> None:
        await blocked.wait()

    limiter = ImageHostLimiter(clock=fake.clock, sleep=blocked_sleep)
    first = await limiter.acquire(ImageSlotClass.COVER, HOST)
    first.release()
    waiters = [
        asyncio.create_task(limiter.acquire(ImageSlotClass.COVER, HOST))
        for _ in range(COVER_SLOTS)
    ]
    await _let_waiters_run()
    assert all(not waiter.done() for waiter in waiters)

    for waiter in waiters:
        waiter.cancel()
    await asyncio.gather(*waiters, return_exceptions=True)

    fake.now += 10
    for _ in range(COVER_SLOTS):
        fake.now += PACE
        assert limiter.try_acquire(ImageSlotClass.COVER, HOST) is not None


async def test_cancelling_while_waiting_for_a_slot_leaks_nothing() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    held = [_take(limiter, fake, ImageSlotClass.COVER) for _ in range(COVER_SLOTS)]
    waiter = asyncio.create_task(limiter.acquire(ImageSlotClass.COVER, HOST))
    await _let_waiters_run()
    waiter.cancel()
    await asyncio.gather(waiter, return_exceptions=True)

    for slot in held:
        slot.release()
    await _let_waiters_run()
    for _ in range(COVER_SLOTS):
        _take(limiter, fake, ImageSlotClass.COVER)


async def test_async_with_releases_on_exit_even_on_error() -> None:
    fake = FakeTime()
    limiter = _limiter(fake)
    with pytest.raises(RuntimeError):
        async with await limiter.acquire(ImageSlotClass.COVER, HOST):
            raise RuntimeError("fallo de descarga")
    fake.now += 1
    for _ in range(COVER_SLOTS):
        _take(limiter, fake, ImageSlotClass.COVER)
