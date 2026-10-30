"""M22 S13: `melora_lastfm_scrobbling` -> `lastfm.scrobbling_changed` (spec m22 §2.6, S-1).

El NOTIFY real de extremo a extremo está en `tests/integration/test_lastfm_scrobbling_event.py`.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from melora.lastfm.scrobbling_notify import (
    SCROBBLING_CHANNEL,
    build_scrobbling_announcer,
    notify_scrobbling_changed,
)
from melora.realtime.hub import LASTFM_SCROBBLING_CHANGED, HubEvent, HubRegistry, UserHub
from melora.realtime.listener import RealtimeListener, parse_scrobbling_payload
from melora.realtime.stream_queue import STREAM_QUEUE_CAPACITY, StreamQueue

TIMEOUT = 2.0
ALICE = uuid.UUID("00000000-0000-0000-0000-00000000000a")
BOB = uuid.UUID("00000000-0000-0000-0000-00000000000b")


class RecordingConnection:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def execute(self, statement: object, params: dict[str, object]) -> None:
        self.calls.append(params)


class FakeEngine:
    def __init__(self, fail: bool = False) -> None:
        self.connection = RecordingConnection()
        self.fail = fail

    def begin(self) -> "FakeEngine":
        return self

    async def __aenter__(self) -> RecordingConnection:
        if self.fail:
            raise ConnectionError("password=secreto")
        return self.connection

    async def __aexit__(self, *exc_info: object) -> None:
        return None


async def test_el_aviso_lleva_solo_el_usuario() -> None:
    connection = RecordingConnection()
    await notify_scrobbling_changed(connection, ALICE)  # type: ignore[arg-type]

    (call,) = connection.calls
    assert call["channel"] == SCROBBLING_CHANNEL == "melora_lastfm_scrobbling"
    assert json.loads(str(call["payload"])) == {"user_id": str(ALICE)}


async def test_un_fallo_del_aviso_no_rompe_al_emisor_ni_se_loguea_su_texto(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("WARNING")
    await build_scrobbling_announcer(FakeEngine(fail=True))(ALICE)  # type: ignore[arg-type]

    assert "ConnectionError" in caplog.text
    assert "secreto" not in caplog.text
    assert str(ALICE) not in caplog.text


def test_el_aviso_valido_da_el_usuario() -> None:
    assert parse_scrobbling_payload(json.dumps({"user_id": str(ALICE)})) == ALICE


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "basura",
        "[]",
        "{}",
        json.dumps({"user_id": str(ALICE), "state": "linked"}),
        json.dumps({"user_id": str(ALICE).upper()}),
        json.dumps({"user_id": "{" + str(ALICE) + "}"}),
        json.dumps({"user_id": 1}),
        '{"user_id": "%s", "user_id": "%s"}' % (ALICE, BOB),
        json.dumps({"user_id": str(ALICE)}) + " " * 200,
    ],
)
def test_el_aviso_invalido_se_descarta(raw: str) -> None:
    assert parse_scrobbling_payload(raw) is None


# --- listener ---------------------------------------------------------------------------------


class FakeConnection:
    def __init__(self) -> None:
        self.listeners: dict[str, object] = {}

    def add_termination_listener(self, callback: object) -> None:
        pass

    async def add_listener(self, channel: str, callback: object) -> None:
        self.listeners[channel] = callback

    async def execute(self, query: str, timeout: float | None = None) -> str:
        return "SELECT 1"

    async def close(self, timeout: float | None = None) -> None:
        pass

    def deliver(self, channel: str, payload: str) -> None:
        self.listeners[channel](self, 1, channel, payload)  # type: ignore[operator]


async def test_una_rafaga_se_funde_y_un_usuario_inexistente_no_se_entrega() -> None:
    connection = FakeConnection()
    reads: list[list[uuid.UUID]] = []
    sink: list[list[uuid.UUID]] = []

    async def connect() -> FakeConnection:
        return connection

    async def read(user_ids: list[uuid.UUID]) -> list[uuid.UUID]:
        reads.append(list(user_ids))
        return [user_id for user_id in user_ids if user_id == ALICE]

    async def window(_seconds: float) -> None:
        await asyncio.sleep(0)

    listener = RealtimeListener(
        connect=connect,
        on_downloads_changed=lambda: None,
        on_progress=lambda _notice: None,
        on_reconnect=lambda: None,
        read_existing_users=read,
        on_scrobbling_changes=sink.append,
        scrobbling_sleep=window,
    )
    task = asyncio.create_task(listener.run())
    try:
        async with asyncio.timeout(TIMEOUT):
            while SCROBBLING_CHANNEL not in connection.listeners:
                await asyncio.sleep(0.001)
            for user in (ALICE, ALICE, BOB):
                connection.deliver(SCROBBLING_CHANNEL, json.dumps({"user_id": str(user)}))
            while not sink:
                await asyncio.sleep(0.001)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert reads == [[ALICE, BOB]]
    assert sink == [[ALICE]]


# --- hub: sólo al dueño ------------------------------------------------------------------------


class Reader:
    async def read_user(self, user_id, *, previous_rows, previous_bulk_ids):  # pragma: no cover
        raise AssertionError("no debe releer descargas")

    async def read_versions(self, user_ids):  # pragma: no cover
        raise AssertionError("no debe leer versiones")


class Subscriber:
    def __init__(self) -> None:
        self.events: list[HubEvent] = []

    def deliver(self, event: HubEvent) -> None:
        self.events.append(event)


def _registry_with(*users: uuid.UUID) -> tuple[HubRegistry, dict[uuid.UUID, Subscriber]]:
    registry = HubRegistry(reader=Reader())
    subscribers = {}
    for user in users:
        subscriber = Subscriber()
        subscribers[user] = subscriber
        hub = registry._hubs.setdefault(user, UserHub(user, registry.reader))
        hub._subscribers.append(subscriber)
    return registry, subscribers


async def test_el_evento_llega_solo_al_dueño_y_sin_datos() -> None:
    registry, subscribers = _registry_with(ALICE, BOB)
    try:
        registry.notify_scrobbling_changes([ALICE])
    finally:
        await registry.shutdown()

    assert subscribers[ALICE].events == [HubEvent(LASTFM_SCROBBLING_CHANGED, {})]
    assert subscribers[BOB].events == []


async def test_un_dueño_sin_stream_abierto_no_hace_nada() -> None:
    registry, subscribers = _registry_with(BOB)
    try:
        registry.notify_scrobbling_changes([ALICE])
    finally:
        await registry.shutdown()

    assert subscribers[BOB].events == []


# --- cola del stream ---------------------------------------------------------------------------


async def test_con_la_cola_llena_el_evento_se_descarta_sin_pedir_foto() -> None:
    queue = StreamQueue()
    for _ in range(STREAM_QUEUE_CAPACITY):
        queue.deliver(HubEvent("downloads.changed", {}))
    queue.deliver(HubEvent(LASTFM_SCROBBLING_CHANGED, {}))

    assert queue.snapshot_wanted is False
    assert len(queue) == STREAM_QUEUE_CAPACITY
