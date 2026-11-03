"""M23b S11b: `melora_personalization_mixes` -> `personalization.invalidated` (spec m23b DM-23, DM-24).

El SQL de la relectura y el NOTIFY real se prueban en la integración.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from melora.lastfm.personalization_notify import PERSONALIZATION_MIXES_CHANNEL
from melora.realtime.hub import PERSONALIZATION_INVALIDATED, HubEvent, HubRegistry, UserHub
from melora.realtime.listener import (
    MixInvalidation,
    RealtimeListener,
    parse_mix_invalidation_payload,
)

TIMEOUT = 2.0
ALICE = uuid.UUID("00000000-0000-0000-0000-00000000000a")
BOB = uuid.UUID("00000000-0000-0000-0000-00000000000b")
MIX = uuid.UUID("00000000-0000-0000-0000-0000000000c1")


def _payload(user: uuid.UUID = ALICE, scope: str = "mixes") -> str:
    return json.dumps({"user_id": str(user), "scope": scope})


def test_el_aviso_valido_da_usuario_y_alcance() -> None:
    assert parse_mix_invalidation_payload(_payload()) == (ALICE, "mixes")
    assert parse_mix_invalidation_payload(_payload(BOB, "all")) == (BOB, "all")


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "basura",
        "[]",
        json.dumps({"user_id": str(ALICE)}),
        json.dumps({"user_id": str(ALICE), "scope": "mixes", "mix_ids": []}),
        json.dumps({"user_id": str(ALICE).upper(), "scope": "mixes"}),
        json.dumps({"user_id": str(ALICE), "scope": "otro"}),
        json.dumps({"user_id": str(ALICE), "scope": None}),
        json.dumps({"user_id": str(ALICE), "scope": ["mixes"]}),
        '{"user_id": "%s", "user_id": "%s", "scope": "mixes"}' % (ALICE, BOB),
        _payload() + " " * 200,
    ],
)
def test_el_aviso_invalido_se_descarta(raw: str) -> None:
    assert parse_mix_invalidation_payload(raw) is None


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


class Harness:
    def __init__(self) -> None:
        self.connection = FakeConnection()
        self.reads: list[list[tuple[uuid.UUID, str]]] = []
        self.sink: list[list[MixInvalidation]] = []

    async def connect(self) -> FakeConnection:
        return self.connection

    async def read(self, notices: list[tuple[uuid.UUID, str]]) -> list[MixInvalidation]:
        self.reads.append(list(notices))
        return [MixInvalidation(user, scope, (MIX,)) for user, scope in notices if user == ALICE]

    async def window(self, seconds: float) -> None:
        await asyncio.sleep(0)

    def listener(self) -> RealtimeListener:
        return RealtimeListener(
            connect=self.connect,
            on_downloads_changed=lambda: None,
            on_progress=lambda _notice: None,
            on_reconnect=lambda: None,
            read_mix_invalidations=self.read,
            on_mix_invalidations=self.sink.append,
            mix_invalidation_sleep=self.window,
        )

    async def wait_for_sink(self, batches: int) -> None:
        async def poll() -> None:
            while len(self.sink) < batches:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)

    async def wait_listening(self) -> None:
        async def poll() -> None:
            while PERSONALIZATION_MIXES_CHANNEL not in self.connection.listeners:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, TIMEOUT)


async def test_se_releen_los_ids_y_se_entrega_lo_releido() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(PERSONALIZATION_MIXES_CHANNEL, _payload(ALICE))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert harness.reads == [[(ALICE, "mixes")]]
    assert harness.sink == [[MixInvalidation(ALICE, "mixes", (MIX,))]]


async def test_en_una_rafaga_all_gana_a_mixes_y_es_una_sola_relectura() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(PERSONALIZATION_MIXES_CHANNEL, _payload(ALICE, "mixes"))
    harness.connection.deliver(PERSONALIZATION_MIXES_CHANNEL, _payload(ALICE, "all"))
    harness.connection.deliver(PERSONALIZATION_MIXES_CHANNEL, _payload(ALICE, "mixes"))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert harness.reads == [[(ALICE, "all")]]


async def test_un_aviso_malformado_se_descarta_sin_tirar_el_puente(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("WARNING")
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(PERSONALIZATION_MIXES_CHANNEL, "secreto-basura")
    for _ in range(20):
        await asyncio.sleep(0)
    assert harness.reads == []
    harness.connection.deliver(PERSONALIZATION_MIXES_CHANNEL, _payload(ALICE))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert "secreto-basura" not in caplog.text


async def test_sin_lector_no_se_escucha_el_canal() -> None:
    harness = Harness()
    listener = RealtimeListener(
        connect=harness.connect,
        on_downloads_changed=lambda: None,
        on_progress=lambda _notice: None,
        on_reconnect=lambda: None,
    )
    task = asyncio.create_task(listener.run())
    while "melora_downloads" not in harness.connection.listeners:
        await asyncio.sleep(0.001)
    await _stop(task)

    assert PERSONALIZATION_MIXES_CHANNEL not in harness.connection.listeners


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


async def test_el_evento_lleva_ids_como_texto_y_llega_solo_al_dueño() -> None:
    registry, subscribers = _registry_with(ALICE, BOB)
    try:
        registry.notify_mix_invalidations([MixInvalidation(ALICE, "mixes", (MIX,))])
    finally:
        await registry.shutdown()

    assert subscribers[ALICE].events == [
        HubEvent(PERSONALIZATION_INVALIDATED, {"scope": "mixes", "mix_ids": [str(MIX)]})
    ]
    assert subscribers[BOB].events == []


async def test_tras_una_caida_todos_los_conectados_reciben_all_sin_ids() -> None:
    registry, subscribers = _registry_with(ALICE, BOB)
    try:
        registry.notify_all_personalization_invalidated()
    finally:
        await registry.shutdown()

    expected = [HubEvent(PERSONALIZATION_INVALIDATED, {"scope": "all", "mix_ids": []})]
    assert subscribers[ALICE].events == expected
    assert subscribers[BOB].events == expected


async def test_tras_una_caida_todos_los_conectados_releen_vinculo_y_scrobbling_sin_datos() -> None:
    registry, subscribers = _registry_with(ALICE, BOB)
    try:
        registry.notify_all_lastfm_reread()
    finally:
        await registry.shutdown()

    expected = [
        HubEvent("account.link_changed", {"provider": "lastfm", "state": None}),
        HubEvent("lastfm.scrobbling_changed", {}),
    ]
    assert subscribers[ALICE].events == expected
    assert subscribers[BOB].events == expected
