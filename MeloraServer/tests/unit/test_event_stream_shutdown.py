"""M19 S9c: apagado de los streams y pendientes de la revisión R12 (sin base ni red)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Collection, Mapping
from datetime import datetime, timedelta, timezone

import pytest

from melora.interfaces.http.event_stream_liveness import EventStreamLiveness
from melora.realtime.downloads_delta import RowBody, RowKey
from melora.realtime.event_stream import StreamFrame, run_event_stream, supervise_event_stream
from melora.realtime.hub import (
    DOWNLOADS_CHANGED,
    DownloadsReading,
    HubEvent,
    HubRegistry,
    Subscriber,
)
from melora.realtime.stream_queue import StreamQueue

USER = uuid.UUID(int=1)
SESSION = uuid.UUID(int=7)
TIMEOUT = 3.0
NOW = datetime(2026, 10, 21, 10, 0, 0, 250000, tzinfo=timezone.utc)
SERVER_UNAVAILABLE = StreamFrame("stream_closing", {"reason": "server_unavailable", "retryable": True})


class FakeReader:
    def __init__(self) -> None:
        self.users_read: list[uuid.UUID] = []

    async def read_user(
        self,
        user_id: uuid.UUID,
        *,
        previous_rows: Mapping[RowKey, RowBody],
        previous_bulk_ids: Collection[str],
    ) -> DownloadsReading:
        self.users_read.append(user_id)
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


class AliveLiveness:
    async def is_alive(
        self, session_id: uuid.UUID, user_id: uuid.UUID, *, can_see_downloads: bool
    ) -> bool:
        return True


@pytest.fixture
async def registry() -> AsyncIterator[tuple[HubRegistry, FakeReader]]:
    reader = FakeReader()
    hubs = HubRegistry(reader=reader, min_interval_seconds=0.0)
    try:
        yield hubs, reader
    finally:
        await asyncio.wait_for(hubs.shutdown(), TIMEOUT)


def _stream(
    hubs: HubRegistry, *, expires_in: float = 600.0, shutdown: asyncio.Event | None = None
) -> AsyncIterator[StreamFrame]:
    return supervise_event_stream(
        hubs=hubs,
        liveness=AliveLiveness(),
        user_id=USER,
        session_id=SESSION,
        can_see_downloads=True,
        access_token_expires_at=NOW + timedelta(seconds=expires_in),
        shutdown=shutdown,
        now=lambda: NOW,
    )


async def _collect(stream: AsyncIterator[StreamFrame]) -> list[StreamFrame]:
    async def run() -> list[StreamFrame]:
        return [frame async for frame in stream]

    return await asyncio.wait_for(run(), TIMEOUT)


# --- apagado --------------------------------------------------------------


async def test_el_apagado_cierra_el_stream_con_server_unavailable_y_da_de_baja(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    shutdown = asyncio.Event()
    stream = _stream(hubs, shutdown=shutdown)
    assert (await asyncio.wait_for(anext(stream), TIMEOUT)).type == "hello"
    assert (await asyncio.wait_for(anext(stream), TIMEOUT)).type == "downloads.snapshot"
    assert len(hubs) == 1

    shutdown.set()
    frames = await _collect(stream)

    assert frames == [SERVER_UNAVAILABLE]
    assert len(hubs) == 0


async def test_el_apagado_da_de_baja_aunque_el_cliente_no_lea(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    shutdown = asyncio.Event()
    stream = _stream(hubs, shutdown=shutdown)
    await asyncio.wait_for(anext(stream), TIMEOUT)
    await asyncio.wait_for(anext(stream), TIMEOUT)

    shutdown.set()  # el cliente deja de leer a partir de aquí

    async def wait_until_empty() -> None:
        while len(hubs) != 0:
            await asyncio.sleep(0.01)

    await asyncio.wait_for(wait_until_empty(), TIMEOUT)
    assert await _collect(stream) == [SERVER_UNAVAILABLE]


# --- R12-M2: sin hub no hay bucle activo ------------------------------------


class _HubsThatVanished:
    """Un registro cuyo hub ya no existe (el servidor se apaga): da de alta al
    stream, y después `resend_snapshot` no encuentra hub."""

    def __init__(self) -> None:
        self.queue: StreamQueue | None = None

    async def subscribe(
        self, user_id: uuid.UUID, subscriber: Subscriber, session_id: uuid.UUID | None = None
    ) -> None:
        self.queue = subscriber  # type: ignore[assignment]

    async def resend_snapshot(self, user_id: uuid.UUID, subscriber: Subscriber) -> bool:
        return False

    def unsubscribe(self, user_id: uuid.UUID, subscriber: Subscriber) -> None:
        return None


async def test_si_el_hub_ya_no_existe_al_pedir_la_foto_el_stream_termina_con_trama_final() -> None:
    hubs = _HubsThatVanished()
    stream = run_event_stream(
        hubs=hubs,  # type: ignore[arg-type]
        user_id=USER,
        session_id=SESSION,
        stream_ttl_seconds=60,
        now=lambda: NOW,
        queue_capacity=1,
    )
    assert (await asyncio.wait_for(anext(stream), TIMEOUT)).type == "hello"
    task = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.05)
    assert hubs.queue is not None
    # Dos `changed` con capacidad 1: desborda y pide una foto.
    hubs.queue.deliver(HubEvent(DOWNLOADS_CHANGED, {"version": 2}))
    hubs.queue.deliver(HubEvent(DOWNLOADS_CHANGED, {"version": 3}))
    assert hubs.queue.snapshot_wanted

    frame = await asyncio.wait_for(task, TIMEOUT)

    assert frame == SERVER_UNAVAILABLE
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(stream), TIMEOUT)


async def test_resend_snapshot_dice_si_habia_hub(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    assert await hubs.resend_snapshot(USER, StreamQueue()) is False

    queue = StreamQueue()
    await hubs.subscribe(USER, queue)
    assert await hubs.resend_snapshot(USER, queue) is True
    hubs.unsubscribe(USER, queue)


# --- R12-B2: un token sin vida no paga la foto ------------------------------


async def test_un_token_ya_caducado_no_suscribe_ni_lee_la_foto(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, reader = registry

    frames = await _collect(_stream(hubs, expires_in=-5.0))

    assert [f.type for f in frames] == ["hello", "reauthorize_required"]
    assert frames[-1].data == {"reason": "token_expired"}
    assert reader.users_read == []
    assert len(hubs) == 0


# --- R12-B1 / A12-H3: last_seen_at mientras dura el stream -------------------


class _Result:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict[str, object]]:
        return self._rows


class _Connection:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    async def __aenter__(self) -> "_Connection":
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def execute(self, _statement: object, _params: object = None) -> _Result:
        return _Result(self._rows)


class _Engine:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def connect(self) -> _Connection:
        return _Connection(self._rows)


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "user_id": USER,
        "revoked_at": None,
        "expires_at": NOW + timedelta(days=1),
        "status": "active",
        "role": "owner",
        "permission": None,
        "granted": None,
    }
    row.update(overrides)
    return row


def _liveness(rows: list[dict[str, object]], touched: list[uuid.UUID]) -> EventStreamLiveness:
    async def touch(session_id: uuid.UUID) -> None:
        touched.append(session_id)

    return EventStreamLiveness(
        engine=_Engine(rows),  # type: ignore[arg-type]
        clock=lambda: NOW,
        touch_last_seen=touch,
    )


async def test_una_sesion_viva_toca_last_seen_en_cada_revalidacion() -> None:
    touched: list[uuid.UUID] = []

    alive = await _liveness([_row()], touched).is_alive(SESSION, USER, can_see_downloads=True)

    assert alive is True
    assert touched == [SESSION]


_WITHOUT_DOWNLOADS = {"permission": "downloads.request", "granted": False}


@pytest.mark.parametrize(
    ("overrides", "admitted_with_downloads", "expected_alive"),
    [
        (_WITHOUT_DOWNLOADS, False, True),
        (_WITHOUT_DOWNLOADS, True, False),
        ({}, False, False),
        ({}, True, True),
    ],
)
async def test_el_permiso_de_descargas_debe_coincidir_con_el_de_la_admision(
    overrides: dict[str, object], admitted_with_downloads: bool, expected_alive: bool
) -> None:
    touched: list[uuid.UUID] = []

    alive = await _liveness([_row(**overrides)], touched).is_alive(
        SESSION, USER, can_see_downloads=admitted_with_downloads
    )

    assert alive is expected_alive
    assert touched == ([SESSION] if expected_alive else [])


@pytest.mark.parametrize(
    "overrides", [{"revoked_at": NOW}, {"status": "disabled"}, {"user_id": uuid.UUID(int=2)}]
)
async def test_una_sesion_que_ya_no_vale_no_toca_last_seen(overrides: dict[str, object]) -> None:
    touched: list[uuid.UUID] = []

    alive = await _liveness([_row(**overrides)], touched).is_alive(
        SESSION, USER, can_see_downloads=True
    )

    assert alive is False
    assert touched == []
