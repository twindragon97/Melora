"""M23a S13: `melora_personalization` -> `personalization.status_changed` (spec m23a-signals §2.1).

El SQL de la relectura y el NOTIFY real se prueban en la integración (S11i).
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from melora.lastfm.personalization_notify import PERSONALIZATION_CHANNEL
from melora.realtime.hub import PERSONALIZATION_STATUS_CHANGED, HubEvent, HubRegistry, UserHub
from melora.realtime.listener import (
    PersonalizationChange,
    RealtimeListener,
    parse_personalization_payload,
)

TIMEOUT = 2.0
ALICE = uuid.UUID("00000000-0000-0000-0000-00000000000a")
BOB = uuid.UUID("00000000-0000-0000-0000-00000000000b")


def _payload(user: uuid.UUID = ALICE, state: str = "warming", reason: str = "initial_sweep") -> str:
    return json.dumps({"user_id": str(user), "state": state, "reason_code": reason})


def test_el_aviso_valido_da_usuario_estado_y_motivo() -> None:
    assert parse_personalization_payload(_payload()) == (ALICE, "warming", "initial_sweep")


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "basura",
        "[]",
        json.dumps({"user_id": str(ALICE), "state": "warming"}),
        json.dumps({"user_id": str(ALICE), "state": "warming", "reason_code": "x", "extra": 1}),
        json.dumps({"user_id": str(ALICE).upper(), "state": "warming", "reason_code": "x"}),
        json.dumps({"user_id": str(ALICE), "state": None, "reason_code": "x"}),
        json.dumps({"user_id": str(ALICE), "state": "warming", "reason_code": ""}),
        json.dumps({"user_id": str(ALICE), "state": "w" * 65, "reason_code": "x"}),
        '{"user_id": "%s", "user_id": "%s", "state": "a", "reason_code": "b"}' % (ALICE, BOB),
        _payload() + " " * 300,
    ],
)
def test_el_aviso_invalido_se_descarta(raw: str) -> None:
    assert parse_personalization_payload(raw) is None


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
        self.reads: list[list[uuid.UUID]] = []
        self.sink: list[list[PersonalizationChange]] = []
        self.published = {
            ALICE: PersonalizationChange(ALICE, "warming", "initial_sweep"),
            BOB: PersonalizationChange(BOB, "not_ready", "insufficient_history"),
        }

    async def connect(self) -> FakeConnection:
        return self.connection

    async def read(self, user_ids: list[uuid.UUID]) -> list[PersonalizationChange]:
        self.reads.append(list(user_ids))
        return [self.published[u] for u in user_ids if u in self.published]

    async def window(self, seconds: float) -> None:
        await asyncio.sleep(0)

    def listener(self) -> RealtimeListener:
        return RealtimeListener(
            connect=self.connect,
            on_downloads_changed=lambda: None,
            on_progress=lambda _notice: None,
            on_reconnect=lambda: None,
            read_personalization=self.read,
            on_personalization_changes=self.sink.append,
            personalization_sleep=self.window,
        )

    async def wait_for_sink(self, batches: int) -> None:
        async def poll() -> None:
            while len(self.sink) < batches:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)

    async def wait_listening(self) -> None:
        async def poll() -> None:
            while PERSONALIZATION_CHANNEL not in self.connection.listeners:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, TIMEOUT)


async def test_se_entrega_lo_publicado_en_la_base_no_lo_que_dice_el_aviso() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(PERSONALIZATION_CHANNEL, _payload(ALICE, "ready", "forjado"))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert harness.sink == [[PersonalizationChange(ALICE, "warming", "initial_sweep")]]


async def test_una_rafaga_del_mismo_usuario_es_una_sola_relectura() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(PERSONALIZATION_CHANNEL, _payload(ALICE))
    harness.connection.deliver(PERSONALIZATION_CHANNEL, _payload(ALICE))
    harness.connection.deliver(PERSONALIZATION_CHANNEL, _payload(BOB))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert harness.reads == [[ALICE, BOB]]


async def test_un_usuario_sin_fila_publicada_no_se_entrega() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(PERSONALIZATION_CHANNEL, _payload(uuid.uuid4()))
    harness.connection.deliver(PERSONALIZATION_CHANNEL, _payload(ALICE))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert harness.sink == [[PersonalizationChange(ALICE, "warming", "initial_sweep")]]


async def test_un_aviso_malformado_se_descarta_sin_tirar_el_puente(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("WARNING")
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(PERSONALIZATION_CHANNEL, "secreto-basura")
    for _ in range(20):
        await asyncio.sleep(0)
    assert harness.reads == []
    # El puente sigue vivo: un aviso válido posterior se entrega.
    harness.connection.deliver(PERSONALIZATION_CHANNEL, _payload(BOB))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert "secreto-basura" not in caplog.text


async def test_un_fallo_de_relectura_no_tira_el_puente(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("WARNING")
    harness = Harness()
    calls = 0
    real_read = harness.read

    async def flaky(user_ids: list[uuid.UUID]) -> list[PersonalizationChange]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("password=secreto")
        return await real_read(user_ids)

    harness.read = flaky  # type: ignore[method-assign]
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(PERSONALIZATION_CHANNEL, _payload(ALICE))
    while calls < 1:
        await asyncio.sleep(0.001)
    harness.connection.deliver(PERSONALIZATION_CHANNEL, _payload(BOB))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert "secreto" not in caplog.text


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

    assert PERSONALIZATION_CHANNEL not in harness.connection.listeners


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


async def test_el_evento_llega_solo_al_dueño_y_sin_user_id() -> None:
    registry, subscribers = _registry_with(ALICE, BOB)
    try:
        registry.notify_personalization_changes(
            [PersonalizationChange(ALICE, "warming", "initial_sweep")]
        )
    finally:
        await registry.shutdown()

    assert subscribers[ALICE].events == [
        HubEvent(
            PERSONALIZATION_STATUS_CHANGED,
            {"state": "warming", "reason_code": "initial_sweep"},
        )
    ]
    assert subscribers[BOB].events == []


async def test_un_dueño_sin_stream_abierto_no_hace_nada() -> None:
    registry, subscribers = _registry_with(BOB)
    try:
        registry.notify_personalization_changes([PersonalizationChange(ALICE, "warming", "x")])
    finally:
        await registry.shutdown()

    assert subscribers[BOB].events == []
