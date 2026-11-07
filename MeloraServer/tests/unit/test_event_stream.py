"""M19 S9a: cola acotada del stream y núcleo `run_event_stream` (sin base ni HTTP)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Collection, Mapping
from datetime import datetime, timedelta, timezone

import pytest

from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.downloads_delta import RowBody, RowKey
from melora.realtime.event_stream import (
    HEARTBEAT_SECONDS,
    MAX_STREAM_TTL_SECONDS,
    StreamFrame,
    format_timestamp,
    supervise_event_stream,
)
from melora.realtime.hub import (
    DOWNLOAD_PROGRESS,
    DOWNLOADS_CHANGED,
    DOWNLOADS_SNAPSHOT,
    DownloadsReading,
    HubEvent,
    HubRegistry,
)
from melora.realtime.stream_queue import STREAM_QUEUE_CAPACITY, StreamQueue

USER = uuid.UUID(int=1)
SESSION = uuid.UUID(int=7)
TIMEOUT = 3.0
NOW = datetime(2026, 10, 21, 10, 0, 0, 250000, tzinfo=timezone.utc)


def _progress(job: str, done: int) -> HubEvent:
    return HubEvent(DOWNLOAD_PROGRESS, {"job_id": job, "bytes_done": done})


def _changed(version: int) -> HubEvent:
    return HubEvent(DOWNLOADS_CHANGED, {"version": version})


def _snapshot(version: int) -> HubEvent:
    return HubEvent(DOWNLOADS_SNAPSHOT, {"version": version})


def _drain(queue: StreamQueue) -> list[HubEvent]:
    events = []
    while (event := queue.pop()) is not None:
        events.append(event)
    return events


# --- cola -----------------------------------------------------------------


def test_el_progreso_se_fusiona_por_job_y_gana_el_ultimo_pasando_al_final() -> None:
    queue = StreamQueue()
    queue.deliver(_progress("a", 1))
    queue.deliver(_changed(2))
    queue.deliver(_progress("a", 5))
    queue.deliver(_progress("b", 9))

    events = _drain(queue)

    # R12-B3: el progreso fusionado no se queda en el hueco del primero, donde
    # adelantaría al `changed` que introduce su intento.
    assert [(e.type, e.data.get("job_id"), e.data.get("bytes_done")) for e in events] == [
        (DOWNLOADS_CHANGED, None, None),
        (DOWNLOAD_PROGRESS, "a", 5),
        (DOWNLOAD_PROGRESS, "b", 9),
    ]


def test_un_progreso_ya_sacado_no_se_fusiona_con_el_siguiente() -> None:
    queue = StreamQueue()
    queue.deliver(_progress("a", 1))
    assert _drain(queue)[0].data["bytes_done"] == 1
    queue.deliver(_progress("a", 2))
    assert [e.data["bytes_done"] for e in _drain(queue)] == [2]


def test_un_changed_que_no_cabe_vacia_la_cola_y_pide_una_foto() -> None:
    queue = StreamQueue(capacity=3)
    for version in (1, 2, 3):
        queue.deliver(_changed(version))
    assert not queue.snapshot_wanted

    queue.deliver(_changed(4))

    assert queue.snapshot_wanted
    assert len(queue) == 0


def test_con_la_foto_pedida_se_descarta_lo_anterior_y_la_foto_la_cumple() -> None:
    queue = StreamQueue(capacity=1)
    queue.deliver(_changed(1))
    queue.deliver(_changed(2))  # desborda
    queue.deliver(_changed(3))
    queue.deliver(_progress("a", 1))
    assert len(queue) == 0

    queue.deliver(_snapshot(4))

    assert not queue.snapshot_wanted
    assert [e.type for e in _drain(queue)] == [DOWNLOADS_SNAPSHOT]


def test_la_foto_sustituye_lo_que_hubiera_en_la_cola() -> None:
    queue = StreamQueue()
    queue.deliver(_changed(1))
    queue.deliver(_progress("a", 1))
    queue.deliver(_snapshot(2))
    queue.deliver(_progress("a", 7))

    events = _drain(queue)

    assert [e.type for e in events] == [DOWNLOADS_SNAPSHOT, DOWNLOAD_PROGRESS]


def test_un_progreso_de_job_nuevo_con_la_cola_llena_se_descarta_sin_pedir_foto() -> None:
    queue = StreamQueue(capacity=2)
    queue.deliver(_changed(1))
    queue.deliver(_progress("a", 1))

    queue.deliver(_progress("b", 1))
    queue.deliver(_progress("a", 2))  # el job que ya está sí se fusiona

    assert not queue.snapshot_wanted
    assert [e.data.get("bytes_done") for e in _drain(queue)] == [None, 2]


def test_la_capacidad_por_defecto_es_la_del_spec() -> None:
    assert STREAM_QUEUE_CAPACITY == 100


async def test_wait_for_activity_despierta_con_un_evento_y_con_la_foto_pedida() -> None:
    queue = StreamQueue(capacity=1)
    waiter = asyncio.create_task(queue.wait_for_activity())
    await asyncio.sleep(0)
    assert not waiter.done()
    queue.deliver(_changed(1))
    await asyncio.wait_for(waiter, TIMEOUT)

    _drain(queue)
    waiter = asyncio.create_task(queue.wait_for_activity())
    await asyncio.sleep(0)
    queue.deliver(_changed(2))
    queue.deliver(_changed(3))  # desborda: no queda nada en la cola, sí una foto pedida
    await asyncio.wait_for(waiter, TIMEOUT)
    assert queue.snapshot_wanted


# --- núcleo del stream ----------------------------------------------------


def _reading(version: int) -> DownloadsReading:
    return DownloadsReading(
        version=version,
        rows={},
        summary={"queued": 0},
        bulks={},
        live_bulk_ids=frozenset(),
        removed_row_states={},
    )


class FakeReader:
    def __init__(self, version: int = 1) -> None:
        self.version = version
        self.fail = False
        self.users_read: list[uuid.UUID] = []

    async def read_user(
        self,
        user_id: uuid.UUID,
        *,
        previous_rows: Mapping[RowKey, RowBody],
        previous_bulk_ids: Collection[str],
    ) -> DownloadsReading:
        await asyncio.sleep(0)
        self.users_read.append(user_id)
        if self.fail:
            raise RuntimeError("base caída")
        return _reading(self.version)

    async def read_versions(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        return {user_id: self.version for user_id in user_ids}


class FakeLiveness:
    def __init__(self) -> None:
        self.alive = True
        self.unavailable = False
        self.crash = False
        self.calls: list[tuple[uuid.UUID, uuid.UUID]] = []
        self.downloads_flags: list[bool] = []

    async def is_alive(
        self, session_id: uuid.UUID, user_id: uuid.UUID, *, can_see_downloads: bool
    ) -> bool:
        self.calls.append((session_id, user_id))
        self.downloads_flags.append(can_see_downloads)
        if self.crash:
            raise ValueError("rol desconocido")
        if self.unavailable:
            raise DatabaseUnavailableError("caída")
        return self.alive


@pytest.fixture
async def registry() -> AsyncIterator[tuple[HubRegistry, FakeReader]]:
    reader = FakeReader()
    hubs = HubRegistry(reader=reader, min_interval_seconds=0.0)
    try:
        yield hubs, reader
    finally:
        await asyncio.wait_for(hubs.shutdown(), TIMEOUT)


def _stream(
    hubs: HubRegistry,
    liveness: FakeLiveness,
    *,
    expires_in: float = 600.0,
    revalidation: float = 30.0,
    capacity: int = STREAM_QUEUE_CAPACITY,
    superseded: asyncio.Event | None = None,
    min_ttl_for_snapshot: float = 0.0,
    can_see_downloads: bool = True,
) -> AsyncIterator[StreamFrame]:
    return supervise_event_stream(
        hubs=hubs,
        liveness=liveness,
        user_id=USER,
        session_id=SESSION,
        can_see_downloads=can_see_downloads,
        access_token_expires_at=NOW + timedelta(seconds=expires_in),
        now=lambda: NOW,
        revalidation_interval_seconds=revalidation,
        min_ttl_for_snapshot_seconds=min_ttl_for_snapshot,
        queue_capacity=capacity,
        superseded=superseded,
    )


async def _next(stream: AsyncIterator[StreamFrame]) -> StreamFrame:
    return await asyncio.wait_for(anext(stream), TIMEOUT)


async def _rest(stream: AsyncIterator[StreamFrame]) -> list[StreamFrame]:
    async def collect() -> list[StreamFrame]:
        return [frame async for frame in stream]

    return await asyncio.wait_for(collect(), TIMEOUT)


async def _close(stream: AsyncIterator[StreamFrame]) -> None:
    await stream.aclose()  # type: ignore[attr-defined]


def test_el_latido_de_hello_es_el_que_inserta_fastapi() -> None:
    from fastapi import sse

    assert HEARTBEAT_SECONDS == sse._PING_INTERVAL


def test_la_marca_de_tiempo_lleva_milisegundos_y_z() -> None:
    assert format_timestamp(NOW) == "2026-10-21T10:00:00.250Z"


async def test_hello_primero_despues_la_foto(registry: tuple[HubRegistry, FakeReader]) -> None:
    hubs, _ = registry
    stream = _stream(hubs, FakeLiveness(), expires_in=840.9)

    hello = await _next(stream)
    snapshot = await _next(stream)
    await _close(stream)

    assert hello.type == "hello"
    assert hello.data == {
        "session_id": str(SESSION),
        "server_time": "2026-10-21T10:00:00.250Z",
        "event_schema_version": 1,
        "heartbeat_s": 15,
        "stream_ttl_s": 840,
    }
    assert snapshot.type == DOWNLOADS_SNAPSHOT
    assert snapshot.data["version"] == 1


async def test_el_ttl_del_hello_tiene_tope_de_una_hora(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    stream = _stream(hubs, FakeLiveness(), expires_in=99999.0)

    hello = await _next(stream)
    await _close(stream)

    assert hello.data["stream_ttl_s"] == int(MAX_STREAM_TTL_SECONDS)


async def test_un_cambio_del_hub_llega_despues_de_la_foto(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, reader = registry
    stream = _stream(hubs, FakeLiveness())
    await _next(stream)
    await _next(stream)

    reader.version = 2
    hub = hubs.hub_of(USER)
    assert hub is not None
    hub.mark_dirty()
    changed = await _next(stream)
    await _close(stream)

    assert changed.type == DOWNLOADS_CHANGED
    assert changed.data["version"] == 2


async def test_el_token_caducado_cierra_con_reauthorize_y_da_de_baja(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry

    frames = await _rest(_stream(hubs, FakeLiveness(), expires_in=0.2))

    assert [f.type for f in frames] == ["hello", DOWNLOADS_SNAPSHOT, "reauthorize_required"]
    assert frames[-1].data == {"reason": "token_expired"}
    assert len(hubs) == 0


async def test_revalida_por_sesion_y_cierra_si_ya_no_vale(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    liveness = FakeLiveness()
    liveness.alive = False

    frames = await _rest(_stream(hubs, liveness, revalidation=0.05))

    assert frames[-1] == StreamFrame("reauthorize_required", {"reason": "session_invalid"})
    assert liveness.calls == [(SESSION, USER)]
    assert len(hubs) == 0


@pytest.mark.parametrize("can_see_downloads", [True, False])
async def test_revalida_con_el_permiso_de_descargas_con_el_que_se_admitio_el_stream(
    registry: tuple[HubRegistry, FakeReader], can_see_downloads: bool
) -> None:
    hubs, _ = registry
    liveness = FakeLiveness()
    liveness.alive = False

    await _rest(_stream(hubs, liveness, revalidation=0.05, can_see_downloads=can_see_downloads))

    assert liveness.downloads_flags == [can_see_downloads]


async def test_una_sesion_viva_se_revalida_cada_intervalo_y_sigue(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    liveness = FakeLiveness()
    stream = _stream(hubs, liveness, revalidation=0.05)
    await _next(stream)
    await _next(stream)

    async def wait_for_two_checks() -> None:
        while len(liveness.calls) < 2:
            await asyncio.sleep(0.01)

    task = asyncio.create_task(anext(stream))  # deja correr el bucle
    try:
        await asyncio.wait_for(wait_for_two_checks(), TIMEOUT)
        assert not task.done()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert len(hubs) == 0


async def test_base_caida_al_revalidar_cierra_con_server_unavailable(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    liveness = FakeLiveness()
    liveness.unavailable = True

    frames = await _rest(_stream(hubs, liveness, revalidation=0.05))

    assert frames[-1] == StreamFrame(
        "stream_closing", {"reason": "server_unavailable", "retryable": True}
    )
    assert len(hubs) == 0


async def test_base_caida_en_la_foto_inicial_cierra_con_server_unavailable(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, reader = registry
    reader.fail = True

    frames = await _rest(_stream(hubs, FakeLiveness()))

    assert [f.type for f in frames] == ["hello", "stream_closing"]
    assert len(hubs) == 0


async def test_cancelar_el_consumidor_da_de_baja_del_hub(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    stream = _stream(hubs, FakeLiveness())
    reached_idle = asyncio.Event()

    async def consume() -> None:
        async for frame in stream:
            if frame.type == DOWNLOADS_SNAPSHOT:
                reached_idle.set()

    task = asyncio.create_task(consume())
    await asyncio.wait_for(reached_idle.wait(), TIMEOUT)
    assert len(hubs) == 1
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert len(hubs) == 0


async def test_cerrar_el_generador_da_de_baja_del_hub(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    stream = _stream(hubs, FakeLiveness())
    await _next(stream)
    await _next(stream)
    assert len(hubs) == 1

    await _close(stream)

    assert len(hubs) == 0


async def test_el_desbordamiento_rehace_la_foto(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, reader = registry
    stream = _stream(hubs, FakeLiveness(), capacity=1)
    await _next(stream)
    await _next(stream)  # foto v1; el consumidor se queda quieto
    hub = hubs.hub_of(USER)
    assert hub is not None

    for version in (2, 3):
        reader.version = version
        hub.mark_dirty()
        while hub.last_sent_version != version:
            await asyncio.sleep(0.01)

    frame = await _next(stream)
    await _close(stream)

    assert frame.type == DOWNLOADS_SNAPSHOT
    assert frame.data["version"] == 3


# --- S9b: ciclo de vida independiente de quien lee --------------------------


async def _wait_until_empty(hubs: HubRegistry) -> None:
    async def poll() -> None:
        while len(hubs) != 0:
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), TIMEOUT)


async def test_un_consumidor_que_no_lee_no_impide_que_el_ttl_cierre_y_de_baja(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    stream = supervise_event_stream(
        hubs=hubs,
        liveness=FakeLiveness(),
        user_id=USER,
        session_id=SESSION,
        can_see_downloads=True,
        access_token_expires_at=NOW + timedelta(seconds=0.2),
        min_ttl_for_snapshot_seconds=0.0,
        now=lambda: NOW,
    )
    await _next(stream)
    await _next(stream)  # a partir de aquí el consumidor no vuelve a leer
    assert len(hubs) == 1

    await _wait_until_empty(hubs)  # sin que nadie avance el generador

    await _close(stream)


async def test_un_consumidor_que_no_lee_tampoco_impide_la_revalidacion(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    liveness = FakeLiveness()
    liveness.alive = False
    stream = _stream(hubs, liveness, revalidation=0.05)
    await _next(stream)
    await _next(stream)

    await _wait_until_empty(hubs)

    assert liveness.calls == [(SESSION, USER)]
    assert await _next(stream) == StreamFrame(
        "reauthorize_required", {"reason": "session_invalid"}
    )
    assert await _rest(stream) == []


async def test_el_desplazamiento_cierra_con_superseded_y_da_de_baja(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    superseded = asyncio.Event()
    stream = _stream(hubs, FakeLiveness(), superseded=superseded)
    await _next(stream)
    await _next(stream)

    superseded.set()
    frames = await _rest(stream)

    assert frames == [StreamFrame("stream_closing", {"reason": "superseded", "retryable": False})]
    assert len(hubs) == 0


async def test_un_fallo_inesperado_al_revalidar_cierra_con_server_unavailable(
    caplog: pytest.LogCaptureFixture,
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    liveness = FakeLiveness()
    liveness.crash = True

    frames = await _rest(_stream(hubs, liveness, revalidation=0.05))
    assert "ValueError" in caplog.text and "rol desconocido" not in caplog.text

    assert frames[-1] == StreamFrame(
        "stream_closing", {"reason": "server_unavailable", "retryable": True}
    )
    assert len(hubs) == 0


async def test_con_menos_vida_que_el_margen_no_se_suscribe_ni_se_lee_la_foto(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    """R13-B1: un token que caduca en 1-2 s no paga la foto."""
    hubs, reader = registry

    frames = await _rest(_stream(hubs, FakeLiveness(), expires_in=0.3, min_ttl_for_snapshot=5.0))

    assert [f.type for f in frames] == ["hello", "reauthorize_required"]
    assert reader.users_read == []
    assert len(hubs) == 0


async def test_con_vida_por_encima_del_margen_si_hay_foto(
    registry: tuple[HubRegistry, FakeReader],
) -> None:
    hubs, _ = registry
    stream = _stream(hubs, FakeLiveness(), expires_in=600.0, min_ttl_for_snapshot=5.0)

    await _next(stream)
    snapshot = await _next(stream)
    await _close(stream)

    assert snapshot.type == DOWNLOADS_SNAPSHOT
