"""M24a-2 S6: recepción de `melora_account_events` en cada `api` y cierre inmediato de streams (ADR-0039 §7, B4)."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator, Collection, Mapping
from datetime import datetime, timedelta, timezone

import pytest

from melora.identity.account_events_notify import SESSION_REVOKED_REASON_CODES
from melora.realtime.downloads_delta import RowBody, RowKey
from melora.realtime.event_stream import StreamFrame, supervise_event_stream
from melora.realtime.hub import DownloadsReading, HubEvent, HubRegistry
from melora.realtime.lifecycle import deliver_and_close_account_streams
from melora.realtime.listener import AccountEvent, RealtimeListener, parse_account_event_payload
from melora.realtime.stream_registry import StreamRegistry, StreamTicket

USER = uuid.UUID(int=1)
OTHER_USER = uuid.UUID(int=2)
SESSION_A = uuid.UUID(int=11)
SESSION_B = uuid.UUID(int=12)
OTHER_USERS_SESSION = uuid.UUID(int=13)
TIMEOUT = 3.0
NOW = datetime(2026, 11, 7, 10, 0, 0, tzinfo=timezone.utc)
SESSION_INVALID = StreamFrame("reauthorize_required", {"reason": "session_invalid"})


class _Reader:
    async def read_user(
        self,
        user_id: uuid.UUID,
        *,
        previous_rows: Mapping[RowKey, RowBody],
        previous_bulk_ids: Collection[str],
    ) -> DownloadsReading:
        return DownloadsReading(
            version=1,
            rows={},
            summary={"queued": 0},
            bulks={},
            live_bulk_ids=frozenset(),
            removed_row_states={},
        )

    async def read_versions(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        return {}


class _NeverRevalidated:
    """Si el cierre dependiera de la revalidación de 30 s, esta prueba lo vería: aquí no se llega."""

    async def is_alive(
        self, session_id: uuid.UUID, user_id: uuid.UUID, *, can_see_downloads: bool
    ) -> bool:
        raise AssertionError("el cierre no debe esperar a la revalidación")


class _Recorder:
    def __init__(self) -> None:
        self.events: list[HubEvent] = []

    def deliver(self, event: HubEvent) -> None:
        self.events.append(event)

    def types(self) -> list[str]:
        return [event.type for event in self.events if event.type != "downloads.snapshot"]


@pytest.fixture
async def hubs() -> AsyncIterator[HubRegistry]:
    registry = HubRegistry(reader=_Reader(), min_interval_seconds=0.0)
    try:
        yield registry
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)


async def _open(
    hubs: HubRegistry, streams: StreamRegistry, user_id: uuid.UUID, session_id: uuid.UUID
) -> tuple[AsyncIterator[StreamFrame], StreamTicket]:
    ticket = streams.admit(session_id, user_id)
    stream = supervise_event_stream(
        hubs=hubs,
        liveness=_NeverRevalidated(),
        user_id=user_id,
        session_id=session_id,
        can_see_downloads=True,
        access_token_expires_at=NOW + timedelta(seconds=600),
        account_closed=ticket.account_closed,
        now=lambda: NOW,
    )
    assert (await asyncio.wait_for(anext(stream), TIMEOUT)).type == "hello"
    assert (await asyncio.wait_for(anext(stream), TIMEOUT)).type == "downloads.snapshot"
    return stream, ticket


async def _final_frames(stream: AsyncIterator[StreamFrame]) -> list[StreamFrame]:
    async def run() -> list[StreamFrame]:
        return [frame async for frame in stream]

    return await asyncio.wait_for(run(), TIMEOUT)


def _status(user_id: uuid.UUID) -> AccountEvent:
    return AccountEvent(user_id, "account.status_changed")


def _permissions(user_id: uuid.UUID) -> AccountEvent:
    return AccountEvent(user_id, "account.permissions_changed", permissions_version=4)


def _revoked(user_id: uuid.UUID, session_id: uuid.UUID) -> AccountEvent:
    return AccountEvent(
        user_id, "session.revoked", session_id=session_id, reason_code="user_revoked"
    )


# --- cierre inmediato -------------------------------------------------------


@pytest.mark.parametrize("make_event", [_status, _permissions])
async def test_status_y_permisos_cierran_todos_los_streams_del_usuario_sin_esperar_la_revalidacion(
    hubs: HubRegistry, make_event
) -> None:
    streams = StreamRegistry()
    stream_a, _ = await _open(hubs, streams, USER, SESSION_A)
    stream_b, _ = await _open(hubs, streams, USER, SESSION_B)
    _, other_ticket = await _open(hubs, streams, OTHER_USER, OTHER_USERS_SESSION)

    deliver_and_close_account_streams(make_event(USER), hubs, streams)

    assert (await _final_frames(stream_a))[-1] == SESSION_INVALID
    assert (await _final_frames(stream_b))[-1] == SESSION_INVALID
    assert not other_ticket.account_closed.is_set()


async def test_session_revoked_cierra_solo_el_stream_de_esa_sesion(hubs: HubRegistry) -> None:
    streams = StreamRegistry()
    stream_a, _ = await _open(hubs, streams, USER, SESSION_A)
    _, ticket_b = await _open(hubs, streams, USER, SESSION_B)

    deliver_and_close_account_streams(_revoked(USER, SESSION_A), hubs, streams)

    assert (await _final_frames(stream_a))[-1] == SESSION_INVALID
    assert not ticket_b.account_closed.is_set()


async def test_session_revoked_no_cierra_la_sesion_de_otro_usuario(hubs: HubRegistry) -> None:
    streams = StreamRegistry()
    _, other_ticket = await _open(hubs, streams, OTHER_USER, OTHER_USERS_SESSION)

    deliver_and_close_account_streams(_revoked(USER, OTHER_USERS_SESSION), hubs, streams)

    assert not other_ticket.account_closed.is_set()


async def test_un_aviso_de_un_usuario_sin_streams_no_hace_nada(hubs: HubRegistry) -> None:
    streams = StreamRegistry()
    _, ticket = await _open(hubs, streams, OTHER_USER, OTHER_USERS_SESSION)

    for event in (_status(USER), _permissions(USER), _revoked(USER, SESSION_A)):
        deliver_and_close_account_streams(event, hubs, streams)

    assert not ticket.account_closed.is_set()
    assert streams.close_user_streams(USER) == 0


# --- entrega ----------------------------------------------------------------


async def test_cada_evento_se_entrega_solo_a_los_streams_de_su_usuario(hubs: HubRegistry) -> None:
    mine, theirs = _Recorder(), _Recorder()
    await hubs.subscribe(USER, mine)
    await hubs.subscribe(OTHER_USER, theirs)

    hubs.notify_account_event(_permissions(USER))
    hubs.notify_account_event(_status(USER))
    hubs.notify_account_event(_revoked(USER, SESSION_A))

    assert mine.types() == ["account.permissions_changed", "account.status_changed", "session.revoked"]
    assert [event.data for event in mine.events[1:]] == [
        {"permissions_version": 4},
        {"status": "disabled"},
        {"session_id": str(SESSION_A), "reason_code": "user_revoked"},
    ]
    assert theirs.types() == []


async def test_session_revoked_llega_tambien_a_los_otros_dispositivos(hubs: HubRegistry) -> None:
    other_device = _Recorder()
    await hubs.subscribe(USER, other_device, session_id=SESSION_B)

    deliver_and_close_account_streams(_revoked(USER, SESSION_A), hubs, StreamRegistry())

    assert other_device.types() == ["session.revoked"]


# --- validación del aviso ---------------------------------------------------


def _raw(**overrides: object) -> str:
    body: dict[str, object] = {
        "user_id": str(USER),
        "type": "session.revoked",
        "session_id": str(SESSION_A),
        "reason_code": "user_revoked",
    }
    body.update(overrides)
    return json.dumps({key: value for key, value in body.items() if value is not None or key in overrides})


def test_los_tres_formatos_que_emite_s5_se_aceptan() -> None:
    assert parse_account_event_payload(_raw()) == _revoked(USER, SESSION_A)
    assert parse_account_event_payload(
        json.dumps({"user_id": str(USER), "type": "account.status_changed", "status": "disabled"})
    ) == _status(USER)
    assert parse_account_event_payload(
        json.dumps(
            {"user_id": str(USER), "type": "account.permissions_changed", "permissions_version": 4}
        )
    ) == _permissions(USER)


def test_cada_codigo_de_revocacion_de_s5_se_acepta() -> None:
    for code in SESSION_REVOKED_REASON_CODES:
        assert parse_account_event_payload(_raw(reason_code=code)) is not None


def test_account_deleted_es_un_codigo_de_revocacion_aceptado() -> None:
    # Fijado por nombre: el bucle de arriba se adapta solo a lo que contenga el conjunto.
    assert "account_deleted" in SESSION_REVOKED_REASON_CODES
    assert parse_account_event_payload(_raw(reason_code="account_deleted")) is not None


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "no es json",
        "[]",
        _raw(type="account.deleted"),
        _raw(type=None),
        _raw(user_id="not-a-uuid"),
        _raw(user_id=USER.hex),
        _raw(session_id="1"),
        _raw(reason_code="made_up"),
        _raw(reason_code=7),
        _raw(extra="x"),
        '{"user_id":"%s","type":"account.status_changed","status":"active"}' % USER,
        '{"user_id":"%s","type":"account.permissions_changed","permissions_version":true}' % USER,
        '{"user_id":"%s","type":"account.permissions_changed","permissions_version":-1}' % USER,
        '{"user_id":"%s","user_id":"%s","type":"account.status_changed","status":"disabled"}'
        % (USER, OTHER_USER),
        "x" * 1000,
    ],
)
def test_los_avisos_invalidos_se_rechazan(payload: str) -> None:
    assert parse_account_event_payload(payload) is None


def _listener(sink: list[AccountEvent]) -> RealtimeListener:
    async def connect() -> None:
        raise AssertionError("no se conecta en esta prueba")

    return RealtimeListener(
        connect=connect,
        on_downloads_changed=lambda: None,
        on_progress=lambda notice: None,
        on_reconnect=lambda: None,
        on_account_event=sink.append,
    )


async def test_el_listener_entrega_el_valido_y_descarta_el_invalido_sin_repetir_el_payload(
    caplog: pytest.LogCaptureFixture,
) -> None:
    received: list[AccountEvent] = []
    listener = _listener(received)

    with caplog.at_level(logging.WARNING):
        listener._on_account_event_message(None, 0, "melora_account_events", _raw(reason_code="SECRET"))
        listener._on_account_event_message(None, 0, "melora_account_events", _raw())

    assert received == [_revoked(USER, SESSION_A)]
    assert "SECRET" not in caplog.text
    assert "Aviso inválido" in caplog.text
