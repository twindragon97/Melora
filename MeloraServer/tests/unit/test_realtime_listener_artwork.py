"""M27 S11a: escucha de `melora_artwork`, relectura en lote y costura hacia S11b."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from melora.media.artwork_refs import ArtworkRef
from melora.realtime.listener import ArtworkChange, RealtimeListener, parse_artwork_payload

TIMEOUT = 2.0
FIRST = uuid.UUID("11111111-1111-4111-8111-111111111111")
SECOND = uuid.UUID("22222222-2222-4222-8222-222222222222")
UNKNOWN = uuid.UUID("33333333-3333-4333-8333-333333333333")
SURVIVOR = uuid.UUID("44444444-4444-4444-8444-444444444444")
UPPER_CASE_UUID = "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"


class _Connection:
    def __init__(self) -> None:
        self.listeners: dict[str, object] = {}
        self.termination: list[object] = []

    async def execute(self, query: str, timeout: float | None = None) -> str:
        return "SELECT 1"

    def terminate(self) -> None:
        pass

    def add_termination_listener(self, callback: object) -> None:
        self.termination.append(callback)

    async def add_listener(self, channel: str, callback: object) -> None:
        self.listeners[channel] = callback

    async def close(self, timeout: float | None = None) -> None:
        pass

    def deliver(self, payload: str) -> None:
        self.listeners["melora_artwork"](self, 1, "melora_artwork", payload)  # type: ignore[operator]

    def drop(self) -> None:
        for callback in self.termination:
            callback(self)  # type: ignore[operator]


class _Harness:
    def __init__(self) -> None:
        self.connections: list[_Connection] = []
        self.reads: list[list[uuid.UUID]] = []
        self.changes: list[list[ArtworkChange]] = []
        self.window_open = asyncio.Event()
        self.known: dict[uuid.UUID, ArtworkRef] = {
            FIRST: ArtworkRef(FIRST, "pending", None, "none"),
            SECOND: ArtworkRef(SURVIVOR, "available", "LKO2?U%2Tw=w", "none"),
        }

    async def connect(self) -> _Connection:
        connection = _Connection()
        self.connections.append(connection)
        return connection

    async def read(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, ArtworkRef]:
        self.reads.append(list(ids))
        return {item: self.known[item] for item in ids if item in self.known}

    async def hold_window(self, _seconds: float) -> None:
        # La ventana de 250 ms la abre y cierra el test, no el reloj.
        await self.window_open.wait()

    async def no_wait(self, _seconds: float) -> None:
        await asyncio.sleep(0)

    def build(self) -> RealtimeListener:
        return RealtimeListener(
            connect=self.connect,
            on_downloads_changed=lambda: None,
            on_progress=lambda _notice: None,
            on_reconnect=lambda: None,
            sleep=self.no_wait,
            read_artwork=self.read,
            on_artwork_changes=self.changes.append,
            artwork_sleep=self.hold_window,
        )

    async def connected(self, count: int = 1) -> _Connection:
        async def poll() -> None:
            while len(self.connections) < count or not self.connections[count - 1].listeners:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)
        return self.connections[count - 1]

    async def next_batch(self) -> list[ArtworkChange]:
        async def poll() -> None:
            while not self.changes:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)
        return self.changes.pop(0)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, TIMEOUT)


def _artwork_tasks() -> list[asyncio.Task[object]]:
    return [task for task in asyncio.all_tasks() if task.get_name() == "artwork-flusher"]


async def test_notifies_within_the_window_produce_one_reread() -> None:
    harness = _Harness()
    task = asyncio.create_task(harness.build().run())
    connection = await harness.connected()

    for payload in (str(FIRST), str(SECOND), str(FIRST), str(SECOND), str(FIRST)):
        connection.deliver(payload)
    await asyncio.sleep(0.01)
    assert harness.reads == []
    harness.window_open.set()
    batch = await harness.next_batch()
    await _stop(task)

    assert len(harness.reads) == 1
    assert sorted(harness.reads[0]) == sorted([FIRST, SECOND])
    assert {change.requested_id for change in batch} == {FIRST, SECOND}


async def test_unknown_and_garbled_payloads_are_ignored() -> None:
    harness = _Harness()
    task = asyncio.create_task(harness.build().run())
    connection = await harness.connected()

    for garbled in ("", "not-a-uuid", "{" + str(FIRST) + "}", UPPER_CASE_UUID, "x" * 5000):
        connection.deliver(garbled)
    connection.deliver(str(UNKNOWN))
    connection.deliver(str(FIRST))
    harness.window_open.set()
    batch = await harness.next_batch()
    await _stop(task)

    assert harness.reads == [[UNKNOWN, FIRST]]
    assert [change.requested_id for change in batch] == [FIRST]


async def test_only_garbled_payloads_never_read() -> None:
    harness = _Harness()
    task = asyncio.create_task(harness.build().run())
    connection = await harness.connected()

    connection.deliver("garbage")
    harness.window_open.set()
    await asyncio.sleep(0.05)
    await _stop(task)

    assert harness.reads == []
    assert harness.changes == []


async def test_alias_resolves_to_the_survivor_with_state_and_blurhash() -> None:
    harness = _Harness()
    task = asyncio.create_task(harness.build().run())
    connection = await harness.connected()

    connection.deliver(str(SECOND))
    harness.window_open.set()
    batch = await harness.next_batch()
    await _stop(task)

    assert batch == [ArtworkChange(SECOND, SURVIVOR, "available", "LKO2?U%2Tw=w")]


async def test_reconnect_subscribes_again() -> None:
    harness = _Harness()
    task = asyncio.create_task(harness.build().run())
    first = await harness.connected()
    first.drop()
    second = await harness.connected(2)
    second.deliver(str(FIRST))
    harness.window_open.set()
    batch = await harness.next_batch()
    await _stop(task)

    assert "melora_artwork" in second.listeners
    assert [change.requested_id for change in batch] == [FIRST]


async def test_a_failed_reread_drops_the_batch_and_keeps_listening() -> None:
    harness = _Harness()
    calls = 0
    real_read = harness.read

    async def flaky(ids: list[uuid.UUID]) -> dict[uuid.UUID, ArtworkRef]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("secret-host down")
        return await real_read(ids)

    listener = RealtimeListener(
        connect=harness.connect,
        on_downloads_changed=lambda: None,
        on_progress=lambda _notice: None,
        on_reconnect=lambda: None,
        sleep=harness.no_wait,
        read_artwork=flaky,
        on_artwork_changes=harness.changes.append,
        artwork_sleep=harness.hold_window,
    )
    task = asyncio.create_task(listener.run())
    connection = await harness.connected()

    harness.window_open.set()
    connection.deliver(str(FIRST))
    await asyncio.sleep(0.05)
    connection.deliver(str(SECOND))
    batch = await harness.next_batch()
    await _stop(task)

    assert [change.requested_id for change in batch] == [SECOND]


async def test_shutdown_leaves_no_tasks() -> None:
    harness = _Harness()
    task = asyncio.create_task(harness.build().run())
    connection = await harness.connected()
    connection.deliver(str(FIRST))
    await asyncio.sleep(0.01)
    assert len(_artwork_tasks()) == 1

    await _stop(task)

    assert _artwork_tasks() == []


async def test_without_a_reader_the_channel_is_not_listened() -> None:
    harness = _Harness()
    listener = RealtimeListener(
        connect=harness.connect,
        on_downloads_changed=lambda: None,
        on_progress=lambda _notice: None,
        on_reconnect=lambda: None,
        sleep=harness.no_wait,
    )
    task = asyncio.create_task(listener.run())
    connection = await harness.connected()
    await _stop(task)

    assert "melora_artwork" not in connection.listeners


@pytest.mark.parametrize("payload", [None, 5, b"x", "", "abc", UPPER_CASE_UUID, "{" + str(FIRST) + "}"])
def test_parse_artwork_payload_rejects_non_canonical(payload: object) -> None:
    assert parse_artwork_payload(payload) is None


def test_parse_artwork_payload_accepts_canonical_uuid() -> None:
    assert parse_artwork_payload(str(FIRST)) == FIRST
