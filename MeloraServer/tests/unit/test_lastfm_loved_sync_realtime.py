"""M22b S7-5: `melora_loved_sync` -> `lastfm.loved_sync.changed {state}` (spec m22b-s7-runner §6, A26).

El NOTIFY real de extremo a extremo y la relectura contra la base son de integración.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from melora.lastfm.loved_sync_notify import LOVED_SYNC_CHANNEL
from melora.realtime.hub import LASTFM_LOVED_SYNC_CHANGED, HubEvent, HubRegistry, UserHub
from melora.realtime.listener import LovedSyncChange, RealtimeListener, parse_loved_sync_payload
from melora.realtime.stream_queue import STREAM_QUEUE_CAPACITY, StreamQueue

TIMEOUT = 2.0
ALICE = uuid.UUID("00000000-0000-0000-0000-00000000000a")
BOB = uuid.UUID("00000000-0000-0000-0000-00000000000b")


def test_el_aviso_valido_da_el_usuario() -> None:
    assert parse_loved_sync_payload(json.dumps({"user_id": str(ALICE)})) == ALICE


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "basura",
        "[]",
        "{}",
        json.dumps({"user_id": str(ALICE), "state": "synced"}),
        json.dumps({"user_id": str(ALICE), "extra": 1}),
        json.dumps({"user_id": str(ALICE).upper()}),
        json.dumps({"user_id": "{" + str(ALICE) + "}"}),
        json.dumps({"user_id": 1}),
        '{"user_id": "%s", "user_id": "%s"}' % (ALICE, BOB),
        json.dumps({"user_id": str(ALICE)}) + " " * 200,
    ],
)
def test_el_aviso_invalido_se_descarta(raw: str) -> None:
    assert parse_loved_sync_payload(raw) is None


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


async def _run_listener(
    payloads: list[str], linked: dict[uuid.UUID, str]
) -> tuple[list[list[uuid.UUID]], list[list[LovedSyncChange]]]:
    """Entrega `payloads` y devuelve las lecturas pedidas y lo entregado al sumidero.

    `linked` hace de base: sólo los usuarios con vínculo tienen estado, como la lectura real.
    """
    connection = FakeConnection()
    reads: list[list[uuid.UUID]] = []
    sink: list[list[LovedSyncChange]] = []

    async def connect() -> FakeConnection:
        return connection

    async def read(user_ids: list[uuid.UUID]) -> list[LovedSyncChange]:
        reads.append(list(user_ids))
        return [LovedSyncChange(user_id, linked[user_id]) for user_id in user_ids if user_id in linked]

    async def window(_seconds: float) -> None:
        await asyncio.sleep(0.01)

    listener = RealtimeListener(
        connect=connect,
        on_downloads_changed=lambda: None,
        on_progress=lambda _notice: None,
        on_reconnect=lambda: None,
        read_loved_sync=read,
        on_loved_sync_changes=sink.append,
        loved_sync_sleep=window,
    )
    task = asyncio.create_task(listener.run())
    try:
        async with asyncio.timeout(TIMEOUT):
            while LOVED_SYNC_CHANNEL not in connection.listeners:
                await asyncio.sleep(0.001)
            for payload in payloads:
                connection.deliver(LOVED_SYNC_CHANNEL, payload)
            await asyncio.sleep(0.1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    return reads, sink


def _payload(user: uuid.UUID) -> str:
    return json.dumps({"user_id": str(user)})


async def test_aviso_valido_relee_y_entrega_el_estado() -> None:
    reads, sink = await _run_listener([_payload(ALICE)], {ALICE: "importing"})

    assert reads == [[ALICE]]
    assert sink == [[LovedSyncChange(ALICE, "importing")]]


async def test_varios_avisos_del_mismo_usuario_en_un_lote_dan_un_evento() -> None:
    reads, sink = await _run_listener([_payload(ALICE)] * 3, {ALICE: "synced"})

    assert reads == [[ALICE]]
    assert sink == [[LovedSyncChange(ALICE, "synced")]]


async def test_usuario_sin_vinculo_no_entrega_nada() -> None:
    reads, sink = await _run_listener([_payload(BOB)], {ALICE: "synced"})

    assert reads == [[BOB]]
    assert sink == []


async def test_cargas_invalidas_se_descartan_sin_leer_y_sin_registrar_la_carga(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("WARNING")
    secret = "carga-secreta-42"
    payloads = [
        "no es json " + secret,
        json.dumps({"user_id": str(ALICE), "extra": secret}),
        json.dumps({"user_id": "no-es-uuid-" + secret}),
    ]

    reads, sink = await _run_listener(payloads, {ALICE: "synced"})

    assert reads == []
    assert sink == []
    assert secret not in caplog.text
    assert str(ALICE) not in caplog.text
    assert LOVED_SYNC_CHANNEL in caplog.text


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


async def test_el_evento_llega_solo_al_dueño_con_el_estado() -> None:
    registry, subscribers = _registry_with(ALICE, BOB)
    try:
        registry.notify_loved_sync_changes([LovedSyncChange(ALICE, "paused")])
    finally:
        await registry.shutdown()

    assert LASTFM_LOVED_SYNC_CHANGED == "lastfm.loved_sync.changed"
    assert subscribers[ALICE].events == [HubEvent(LASTFM_LOVED_SYNC_CHANGED, {"state": "paused"})]
    assert subscribers[BOB].events == []


async def test_con_la_cola_llena_el_evento_se_descarta_sin_pedir_foto() -> None:
    queue = StreamQueue()
    for _ in range(STREAM_QUEUE_CAPACITY):
        queue.deliver(HubEvent("downloads.changed", {}))
    queue.deliver(HubEvent(LASTFM_LOVED_SYNC_CHANGED, {"state": "synced"}))

    assert queue.snapshot_wanted is False
    assert len(queue) == STREAM_QUEUE_CAPACITY
