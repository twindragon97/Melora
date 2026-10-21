"""M19 S8b: registro de hubs, marca de sucio agrupada y tarea del hub (sin base)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Collection, Mapping

import pytest

from melora.realtime.downloads_delta import RowBody, RowKey
from melora.realtime.hub import (
    RETRY_AFTER_FAILURE_SECONDS,
    DownloadsReading,
    HubEvent,
    HubRegistry,
)

USER = uuid.UUID(int=1)
OTHER_USER = uuid.UUID(int=2)
KEY_A = ("track", "a", "default")
KEY_B = ("track", "b", "default")
TIMEOUT = 2.0


def _row(name: str, bytes_done: int = 0) -> dict[str, object]:
    return {
        "track_id": name,
        "variant_key": "default",
        "external_video_id": None,
        "row_state": "queued",
        "bytes_done": bytes_done,
    }


def _reading(
    version: int,
    rows: Mapping[RowKey, RowBody],
    *,
    bulks: Mapping[str, dict[str, object]] | None = None,
    removed_row_states: Mapping[RowKey, str] | None = None,
) -> DownloadsReading:
    return DownloadsReading(
        version=version,
        rows=rows,
        summary={"queued": len(rows)},
        bulks=bulks or {},
        removed_row_states=removed_row_states or {},
    )


class FakeReader:
    def __init__(self) -> None:
        self.readings: dict[uuid.UUID, DownloadsReading] = {}
        self.read_calls: list[tuple[uuid.UUID, Mapping[RowKey, RowBody], Collection[str]]] = []
        self.version_calls: list[list[uuid.UUID]] = []
        self.fail_reads = 0
        self.fail_versions = False

    async def read_user(
        self,
        user_id: uuid.UUID,
        *,
        previous_rows: Mapping[RowKey, RowBody],
        previous_bulk_ids: Collection[str],
    ) -> DownloadsReading:
        self.read_calls.append((user_id, previous_rows, previous_bulk_ids))
        if self.fail_reads:
            self.fail_reads -= 1
            raise RuntimeError("base caída")
        return self.readings[user_id]

    async def read_versions(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        self.version_calls.append(list(user_ids))
        if self.fail_versions:
            raise RuntimeError("base caída")
        return {uid: self.readings[uid].version for uid in user_ids if uid in self.readings}


class FakeTime:
    """Reloj y espera inyectables: dormir avanza el reloj sin esperar."""

    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)


class QueueSubscriber:
    def __init__(self) -> None:
        self.events: asyncio.Queue[HubEvent] = asyncio.Queue()

    def deliver(self, event: HubEvent) -> None:
        self.events.put_nowait(event)

    async def next(self) -> HubEvent:
        return await asyncio.wait_for(self.events.get(), TIMEOUT)


@pytest.fixture
async def world() -> AsyncIterator[tuple[HubRegistry, FakeReader, FakeTime]]:
    reader = FakeReader()
    fake_time = FakeTime()
    registry = HubRegistry(reader=reader, clock=fake_time.clock, sleep=fake_time.sleep)
    try:
        yield registry, reader, fake_time
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)


async def _settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


async def test_emite_downloads_changed_con_upserts_removed_bulks_y_summary(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a"), KEY_B: _row("b")})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    await hub.snapshot()

    reader.readings[USER] = _reading(
        2,
        {KEY_B: _row("b", bytes_done=5)},
        bulks={"bulk-1": {"id": "bulk-1"}},
        removed_row_states={KEY_A: "available"},
    )
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.type == "downloads.changed"
    assert event.data == {
        "version": 2,
        "upserts": [_row("b", bytes_done=5)],
        "removed": [
            {
                "track_id": "a",
                "external_video_id": None,
                "variant_key": "default",
                "row_state": "available",
            }
        ],
        "bulks": [{"id": "bulk-1"}],
        "summary": {"queued": 1},
    }


async def test_la_relectura_recibe_la_foto_anterior_y_los_lotes_anteriores(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a")}, bulks={"bulk-1": {"id": "bulk-1"}})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    await hub.snapshot()
    reader.readings[USER] = _reading(2, {})
    hub.mark_dirty()
    await subscriber.next()

    _, previous_rows, previous_bulk_ids = reader.read_calls[-1]
    assert list(previous_rows) == [KEY_A]
    assert set(previous_bulk_ids) == {"bulk-1"}


async def test_si_la_version_no_supera_la_enviada_no_se_emite_nada(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(5, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    await hub.snapshot()
    reader.readings[USER] = _reading(5, {KEY_B: _row("b")})  # misma versión
    hub.mark_dirty()
    await _settle()

    assert subscriber.events.empty()
    assert len(reader.read_calls) == 2  # sí releyó, pero no emitió


async def test_version_mayor_con_delta_vacio_emite_igualmente(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    await hub.snapshot()
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.data["version"] == 2
    assert event.data["upserts"] == []
    assert event.data["removed"] == []
    assert hub.last_sent_version == 2


async def test_sin_foto_previa_la_primera_relectura_la_toma_y_no_emite(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(3, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    hub.mark_dirty()
    await _settle()

    assert subscriber.events.empty()
    assert hub.last_sent_version == 3


async def test_no_relee_antes_de_250_ms_desde_la_anterior(world) -> None:
    registry, reader, fake_time = world
    reader.readings[USER] = _reading(1, {})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    await hub.snapshot()
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    hub.mark_dirty()
    await subscriber.next()  # primera relectura del hilo: sin espera previa
    fake_time.now += 0.1
    reader.readings[USER] = _reading(3, {KEY_A: _row("a"), KEY_B: _row("b")})
    hub.mark_dirty()
    await subscriber.next()

    assert fake_time.sleeps == [pytest.approx(0.15)]


async def test_una_marca_durante_la_relectura_no_se_pierde(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    await hub.snapshot()

    original = reader.read_user

    async def read_and_change(user_id, *, previous_rows, previous_bulk_ids):
        reading = await original(user_id, previous_rows=previous_rows, previous_bulk_ids=previous_bulk_ids)
        if reading.version == 2:
            # Llega un cambio mientras se relee: marca de nuevo.
            reader.readings[USER] = _reading(3, {KEY_B: _row("b")})
            hub.mark_dirty()
        return reading

    reader.read_user = read_and_change  # type: ignore[method-assign]
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    hub.mark_dirty()

    first = await subscriber.next()
    second = await subscriber.next()
    assert first.data["version"] == 2
    assert second.data["version"] == 3


async def test_fallo_de_lectura_reintenta_tras_la_espera_de_fallo(world) -> None:
    registry, reader, fake_time = world
    reader.readings[USER] = _reading(1, {})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    await hub.snapshot()
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    reader.fail_reads = 1
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.data["version"] == 2
    assert RETRY_AFTER_FAILURE_SECONDS in fake_time.sleeps


async def test_un_suscriptor_que_falla_no_impide_entregar_a_los_demas(world) -> None:
    registry, reader, _ = world

    class Broken:
        def deliver(self, event: HubEvent) -> None:
            raise RuntimeError("cola rota")

    reader.readings[USER] = _reading(1, {})
    good = QueueSubscriber()
    hub = registry.subscribe(USER, Broken())
    registry.subscribe(USER, good)
    await hub.snapshot()
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    hub.mark_dirty()

    assert (await good.next()).data["version"] == 2


async def test_avisos_agrupados_una_sola_comparacion(world) -> None:
    registry, reader, fake_time = world
    reader.readings[USER] = _reading(1, {})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    await hub.snapshot()
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})

    registry.notify_downloads_changed()
    await subscriber.next()
    assert len(reader.version_calls) == 1

    # Un chorro de avisos dentro de los 250 ms siguientes: una sola comparación más.
    reader.readings[USER] = _reading(3, {KEY_A: _row("a", 1)})
    for _ in range(50):
        registry.notify_downloads_changed()
    event = await subscriber.next()

    assert event.data["version"] == 3
    assert len(reader.version_calls) == 2
    assert fake_time.sleeps  # el segundo aviso tuvo que esperar al intervalo


async def test_la_comparacion_usa_una_consulta_para_todos_los_hubs(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {})
    reader.readings[OTHER_USER] = _reading(1, {})
    first, second = QueueSubscriber(), QueueSubscriber()
    hub_a = registry.subscribe(USER, first)
    hub_b = registry.subscribe(OTHER_USER, second)
    await hub_a.snapshot()
    await hub_b.snapshot()
    reader.readings[OTHER_USER] = _reading(2, {KEY_B: _row("b")})
    reader.read_calls.clear()

    registry.notify_downloads_changed()
    event = await second.next()
    await _settle()

    assert event.data["version"] == 2
    assert first.events.empty()
    # Su versión no cambió: no se marcó sucio, así que ni siquiera se releyó.
    assert [call[0] for call in reader.read_calls] == [OTHER_USER]
    assert len(reader.version_calls) == 1
    assert set(reader.version_calls[0]) == {USER, OTHER_USER}


async def test_aviso_sin_hubs_no_consulta_nada(world) -> None:
    registry, reader, _ = world
    registry.notify_downloads_changed()
    await _settle()
    assert reader.version_calls == []


async def test_reconexion_marca_todos_sucios_sin_comparar_versiones(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {})
    reader.readings[OTHER_USER] = _reading(1, {})
    first, second = QueueSubscriber(), QueueSubscriber()
    hub_a = registry.subscribe(USER, first)
    hub_b = registry.subscribe(OTHER_USER, second)
    await hub_a.snapshot()
    await hub_b.snapshot()
    reader.read_calls.clear()
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    reader.readings[OTHER_USER] = _reading(2, {KEY_B: _row("b")})

    registry.mark_all_dirty()

    assert (await first.next()).data["version"] == 2
    assert (await second.next()).data["version"] == 2
    assert reader.version_calls == []


async def test_si_falla_la_consulta_de_versiones_se_marca_todo_sucio(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {})
    subscriber = QueueSubscriber()
    hub = registry.subscribe(USER, subscriber)
    await hub.snapshot()
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    reader.fail_versions = True

    registry.notify_downloads_changed()

    assert (await subscriber.next()).data["version"] == 2


async def test_al_irse_el_ultimo_suscriptor_se_descartan_hub_y_estado(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a")})
    first, second = QueueSubscriber(), QueueSubscriber()
    hub = registry.subscribe(USER, first)
    registry.subscribe(USER, second)
    await hub.snapshot()

    registry.unsubscribe(USER, first)
    assert registry.hub_of(USER) is hub  # queda uno
    registry.unsubscribe(USER, second)
    assert registry.hub_of(USER) is None
    assert len(registry) == 0

    # Un stream nuevo del mismo usuario empieza sin foto previa.
    fresh = registry.subscribe(USER, QueueSubscriber())
    assert fresh is not hub
    assert fresh.last_sent_version is None


async def test_ninguna_tarea_del_hub_queda_viva_tras_shutdown() -> None:
    reader = FakeReader()
    reader.readings[USER] = _reading(1, {})
    registry = HubRegistry(reader=reader)
    registry.subscribe(USER, QueueSubscriber())
    registry.subscribe(OTHER_USER, QueueSubscriber())
    registry.notify_downloads_changed()
    await asyncio.wait_for(registry.shutdown(), TIMEOUT)

    leftovers = [
        task.get_name()
        for task in asyncio.all_tasks()
        if task.get_name() in {"realtime-user-hub", "realtime-hub-checker"} and not task.done()
    ]
    assert leftovers == []
