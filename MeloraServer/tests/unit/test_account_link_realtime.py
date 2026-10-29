"""M21 S8: `melora_account_links` -> `account.link_changed` (spec m21 §2.8).

Cubre el emisor (carga mínima, sin datos de la cuenta), el parseo estricto del listener, la
agrupación de ráfagas, la relectura y el hub (sólo el dueño). El SQL de la relectura y el NOTIFY
real se prueban en la integración (T-c).
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from melora.lastfm.link_notify import (
    ACCOUNT_LINKS_CHANNEL,
    build_link_announcer,
    notify_link_changed,
)
from melora.realtime.hub import ACCOUNT_LINK_CHANGED, HubEvent, HubRegistry, UserHub
from melora.realtime.listener import (
    AccountLinkChange,
    RealtimeListener,
    parse_account_link_payload,
)

TIMEOUT = 2.0
ALICE = uuid.UUID("00000000-0000-0000-0000-00000000000a")
BOB = uuid.UUID("00000000-0000-0000-0000-00000000000b")


def _payload(user: uuid.UUID = ALICE, state: str = "linked") -> str:
    return json.dumps({"user_id": str(user), "state": state})


# --- emisor -----------------------------------------------------------------------------


class RecordingConnection:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def execute(self, statement: object, params: dict[str, object]) -> None:
        self.calls.append(params)


async def test_el_aviso_lleva_solo_usuario_y_estado() -> None:
    connection = RecordingConnection()
    await notify_link_changed(connection, ALICE, "pending")  # type: ignore[arg-type]

    (call,) = connection.calls
    assert call["channel"] == ACCOUNT_LINKS_CHANNEL == "melora_account_links"
    assert json.loads(str(call["payload"])) == {"user_id": str(ALICE), "state": "pending"}


async def test_un_estado_desconocido_no_se_emite() -> None:
    connection = RecordingConnection()
    with pytest.raises(ValueError):
        await notify_link_changed(connection, ALICE, "username=bob")  # type: ignore[arg-type]
    assert connection.calls == []


class FakeEngine:
    def __init__(self, fail: bool = False) -> None:
        self.connection = RecordingConnection()
        self.fail = fail
        self.committed = False

    def begin(self) -> "FakeEngine":
        return self

    async def __aenter__(self) -> RecordingConnection:
        if self.fail:
            raise ConnectionError("password=secreto")
        return self.connection

    async def __aexit__(self, *exc_info: object) -> None:
        self.committed = exc_info[0] is None


async def test_el_anunciador_emite_en_su_propia_transaccion() -> None:
    engine = FakeEngine()
    await build_link_announcer(engine)(BOB, "unlinked")  # type: ignore[arg-type]

    assert engine.committed
    assert json.loads(str(engine.connection.calls[0]["payload"])) == {
        "user_id": str(BOB),
        "state": "unlinked",
    }


async def test_un_fallo_del_aviso_no_rompe_al_emisor_ni_se_loguea_su_texto(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("WARNING")
    await build_link_announcer(FakeEngine(fail=True))(ALICE, "linked")  # type: ignore[arg-type]

    assert "ConnectionError" in caplog.text
    assert "secreto" not in caplog.text


# --- parseo estricto ----------------------------------------------------------------------


def test_el_aviso_valido_da_usuario_y_estado() -> None:
    assert parse_account_link_payload(_payload()) == (ALICE, "linked")


@pytest.mark.parametrize("state", ["linked", "unlinked", "pending", "failed", "auth_error"])
def test_cada_estado_del_contrato_se_acepta(state: str) -> None:
    assert parse_account_link_payload(_payload(state=state)) == (ALICE, state)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not json",
        "[]",
        json.dumps({"user_id": str(ALICE)}),
        json.dumps({"state": "linked"}),
        json.dumps({"user_id": str(ALICE), "state": "linked", "username": "bob"}),
        json.dumps({"user_id": str(ALICE).upper(), "state": "linked"}),
        json.dumps({"user_id": "{" + str(ALICE) + "}", "state": "linked"}),
        json.dumps({"user_id": 1, "state": "linked"}),
        json.dumps({"user_id": str(ALICE), "state": "otro"}),
        json.dumps({"user_id": str(ALICE), "state": None}),
        '{"user_id": "%s", "user_id": "%s", "state": "linked"}' % (ALICE, BOB),
        json.dumps({"user_id": str(ALICE), "state": "linked"}) + " " * 200,
    ],
)
def test_el_aviso_invalido_se_descarta(raw: str) -> None:
    assert parse_account_link_payload(raw) is None


# --- listener: agrupa y relee ----------------------------------------------------------------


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
        self.sink: list[list[AccountLinkChange]] = []
        self.windows: list[float] = []
        self.existing = {ALICE, BOB}

    async def connect(self) -> FakeConnection:
        return self.connection

    async def read(self, notices: list[tuple[uuid.UUID, str]]) -> list[AccountLinkChange]:
        self.reads.append(list(notices))
        return [AccountLinkChange(u, s) for u, s in notices if u in self.existing]

    async def window(self, seconds: float) -> None:
        self.windows.append(seconds)
        await asyncio.sleep(0)

    def listener(self) -> RealtimeListener:
        return RealtimeListener(
            connect=self.connect,
            on_downloads_changed=lambda: None,
            on_progress=lambda _notice: None,
            on_reconnect=lambda: None,
            read_account_links=self.read,
            on_account_link_changes=self.sink.append,
            account_link_sleep=self.window,
        )

    async def wait_for_sink(self, batches: int) -> None:
        async def poll() -> None:
            while len(self.sink) < batches:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)

    async def wait_listening(self) -> None:
        async def poll() -> None:
            while ACCOUNT_LINKS_CHANNEL not in self.connection.listeners:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, TIMEOUT)


async def test_una_rafaga_del_mismo_usuario_se_funde_en_un_evento_con_el_ultimo_estado() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(ACCOUNT_LINKS_CHANNEL, _payload(ALICE, "pending"))
    harness.connection.deliver(ACCOUNT_LINKS_CHANNEL, _payload(ALICE, "linked"))
    harness.connection.deliver(ACCOUNT_LINKS_CHANNEL, _payload(BOB, "failed"))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert harness.reads == [[(ALICE, "linked"), (BOB, "failed")]]
    assert harness.windows[0] == 0.5


async def test_un_usuario_inexistente_no_se_entrega() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    ghost = uuid.uuid4()
    harness.connection.deliver(ACCOUNT_LINKS_CHANNEL, _payload(ghost, "linked"))
    harness.connection.deliver(ACCOUNT_LINKS_CHANNEL, _payload(ALICE, "linked"))
    await harness.wait_for_sink(1)
    await _stop(task)

    assert harness.sink == [[AccountLinkChange(ALICE, "linked")]]


async def test_un_aviso_invalido_no_provoca_ninguna_relectura() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_listening()
    harness.connection.deliver(ACCOUNT_LINKS_CHANNEL, "basura")
    harness.connection.deliver(
        ACCOUNT_LINKS_CHANNEL, json.dumps({"user_id": str(ALICE), "state": "linked", "x": 1})
    )
    for _ in range(20):
        await asyncio.sleep(0)
    await _stop(task)

    assert harness.reads == []
    assert harness.sink == []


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

    assert ACCOUNT_LINKS_CHANNEL not in harness.connection.listeners


# --- hub: sólo al dueño ----------------------------------------------------------------------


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


async def test_el_evento_llega_solo_al_dueño_y_sin_datos_de_la_cuenta() -> None:
    registry, subscribers = _registry_with(ALICE, BOB)
    try:
        registry.notify_account_link_changes([AccountLinkChange(ALICE, "linked")])
    finally:
        await registry.shutdown()

    assert subscribers[ALICE].events == [
        HubEvent(ACCOUNT_LINK_CHANGED, {"provider": "lastfm", "state": "linked"})
    ]
    assert subscribers[BOB].events == []


async def test_un_dueño_sin_stream_abierto_no_hace_nada() -> None:
    registry, subscribers = _registry_with(BOB)
    try:
        registry.notify_account_link_changes([AccountLinkChange(ALICE, "unlinked")])
    finally:
        await registry.shutdown()

    assert subscribers[BOB].events == []
