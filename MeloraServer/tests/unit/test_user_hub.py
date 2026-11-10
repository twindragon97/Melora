"""M19 S8b/S8c: registro de hubs, marca de sucio agrupada, tarea del hub, alta
atómica y progreso (sin base)."""

from __future__ import annotations

import asyncio
import dataclasses
import gc
import logging
import uuid
import weakref
from collections.abc import AsyncIterator, Collection, Mapping

import pytest

from melora.acquisition.models import JobPhase, JobState, RequesterState
from melora.acquisition.store import OwnDownloadSnapshot
from melora.interfaces.http.download_rows import DownloadRowState, merge_download_rows, row_key
from melora.interfaces.http.routes.downloads import download_row_bodies, download_summary_body
from melora.realtime.downloads_delta import RowBody, RowKey
from melora.realtime.hub import (
    MAX_CONCURRENT_HUB_READS,
    RETRY_AFTER_FAILURE_SECONDS,
    RETRY_MAX_SECONDS,
    DownloadsReading,
    HubEvent,
    HubRegistry,
    UserHub,
    retry_delay,
)
from melora.realtime.listener import ProgressNotice

USER = uuid.UUID(int=1)
OTHER_USER = uuid.UUID(int=2)
JOB = uuid.UUID(int=100)
OTHER_JOB = uuid.UUID(int=101)
TRACK = uuid.UUID(int=200)
KEY_A = ("track", "a", "default")
KEY_B = ("track", "b", "default")
TIMEOUT = 2.0


def _row(name: str, state: str = "queued") -> dict[str, object]:
    return {
        "track_id": name,
        "variant_key": "default",
        "external_video_id": None,
        "row_state": state,
    }


def _downloading_row(name: str, job: uuid.UUID = JOB, *, bytes_total: int = 1000) -> dict[str, object]:
    return {
        "job_id": str(job),
        "track_id": name,
        "variant_key": "default",
        "external_video_id": "vid",
        "state": "downloading",
        "row_state": "downloading",
        "phase": "fetching",
        "bytes_done": 0,
        "bytes_total": bytes_total,
        "attempt": None,
        "progress_seq": None,
    }


def _reading(
    version: int,
    rows: Mapping[RowKey, RowBody],
    *,
    bulks: Mapping[str, dict[str, object]] | None = None,
    live_bulk_ids: frozenset[str] | None = None,
    removed_row_states: Mapping[RowKey, str] | None = None,
    paused_by_you: bool = False,
    open_attempts: Mapping[uuid.UUID, int] | None = None,
) -> DownloadsReading:
    bulks = bulks or {}
    return DownloadsReading(
        version=version,
        rows=rows,
        summary={"queued": len(rows)},
        bulks=bulks,
        live_bulk_ids=frozenset(bulks) if live_bulk_ids is None else live_bulk_ids,
        removed_row_states=removed_row_states or {},
        open_attempts=open_attempts or {},
        paused_by_you=paused_by_you,
    )


def _notice(
    seq: int,
    *,
    job: uuid.UUID = JOB,
    attempt: int = 1,
    done: int = 100,
    speed_bps: int | None = None,
) -> ProgressNotice:
    return ProgressNotice(
        job_id=job,
        attempt_no=attempt,
        seq=seq,
        bytes_done=done,
        bytes_total=1000,
        phase=JobPhase.FETCHING,
        speed_bps=speed_bps,
    )


class FakeReader:
    def __init__(self) -> None:
        self.readings: dict[uuid.UUID, DownloadsReading] = {}
        self.read_calls: list[tuple[uuid.UUID, Mapping[RowKey, RowBody], Collection[str]]] = []
        self.version_calls: list[list[uuid.UUID]] = []
        self.fail_reads = 0
        self.fail_versions = False
        self.running = 0
        self.max_running = 0

    async def read_user(
        self,
        user_id: uuid.UUID,
        *,
        previous_rows: Mapping[RowKey, RowBody],
        previous_bulk_ids: Collection[str],
    ) -> DownloadsReading:
        self.read_calls.append((user_id, previous_rows, previous_bulk_ids))
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            for _ in range(3):
                await asyncio.sleep(0)
            if self.fail_reads:
                self.fail_reads -= 1
                raise RuntimeError("base caída")
            return self.readings[user_id]
        finally:
            self.running -= 1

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

    def drain(self) -> list[HubEvent]:
        drained = []
        while not self.events.empty():
            drained.append(self.events.get_nowait())
        return drained


@pytest.fixture
async def world() -> AsyncIterator[tuple[HubRegistry, FakeReader, FakeTime]]:
    reader = FakeReader()
    fake_time = FakeTime()
    registry = HubRegistry(
        reader=reader, clock=fake_time.clock, sleep=fake_time.sleep, jitter=lambda: 1.0
    )
    try:
        yield registry, reader, fake_time
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)


async def _connect(registry: HubRegistry, user: uuid.UUID, subscriber: QueueSubscriber) -> UserHub:
    """Alta de un stream y consumo de su `downloads.snapshot`."""
    hub = await asyncio.wait_for(registry.subscribe(user, subscriber), TIMEOUT)
    assert (await subscriber.next()).type == "downloads.snapshot"
    return hub


async def _settle() -> None:
    for _ in range(40):
        await asyncio.sleep(0)


async def test_emite_downloads_changed_con_upserts_removed_bulks_y_summary(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a"), KEY_B: _row("b")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)

    reader.readings[USER] = _reading(
        2,
        {KEY_B: _row("b", "downloading")},
        bulks={"bulk-1": {"id": "bulk-1"}},
        removed_row_states={KEY_A: "available"},
    )
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.type == "downloads.changed"
    assert event.data == {
        "version": 2,
        "upserts": [_row("b", "downloading")],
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
        "paused_by_you": False,
    }


async def test_la_relectura_recibe_la_foto_anterior_y_los_lotes_vivos_anteriores(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a")}, bulks={"bulk-1": {"id": "bulk-1"}})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(2, {})
    hub.mark_dirty()
    await subscriber.next()

    _, previous_rows, previous_bulk_ids = reader.read_calls[-1]
    assert list(previous_rows) == [KEY_A]
    assert set(previous_bulk_ids) == {"bulk-1"}


async def test_un_lote_cerrado_se_envia_una_vez_y_se_descarta_de_la_foto(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {}, bulks={"bulk-1": {"id": "bulk-1", "state": "active"}})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)

    # El lote se cierra: la relectura aún lo trae (estaba en la foto), ya no vivo.
    reader.readings[USER] = _reading(
        2,
        {},
        bulks={"bulk-1": {"id": "bulk-1", "state": "completed"}},
        live_bulk_ids=frozenset(),
    )
    hub.mark_dirty()
    closed = await subscriber.next()
    assert closed.data["bulks"] == [{"id": "bulk-1", "state": "completed"}]

    reader.readings[USER] = _reading(3, {KEY_A: _row("a")})
    hub.mark_dirty()
    await subscriber.next()

    assert set(reader.read_calls[-1][2]) == set()


async def test_si_la_version_no_supera_la_enviada_no_se_emite_nada(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(5, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(4, {KEY_B: _row("b")})  # versión menor
    hub.mark_dirty()
    await _settle()

    assert subscriber.events.empty()
    assert len(reader.read_calls) == 2  # sí releyó, pero no emitió
    assert hub.last_sent_version == 5


async def test_misma_version_y_queue_wait_cambiado_emite_changed_con_esa_version(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(5, {KEY_A: {**_row("a"), "queue_wait": None}})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    slowed = {**_row("a"), "queue_wait": "slowed_down"}
    reader.readings[USER] = _reading(5, {KEY_A: slowed})
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.type == "downloads.changed"
    assert event.data["version"] == 5
    assert event.data["upserts"] == [slowed]
    assert event.data["removed"] == []


async def test_misma_version_y_nada_cambiado_no_emite(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(5, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(5, {KEY_A: _row("a")})
    hub.mark_dirty()
    await _settle()

    assert subscriber.events.empty()
    assert len(reader.read_calls) == 2


async def test_misma_version_y_solo_paused_by_you_cambiado_emite(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(5, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(5, {KEY_A: _row("a")}, paused_by_you=True)
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.data["version"] == 5
    assert event.data["upserts"] == []
    assert event.data["paused_by_you"] is True


async def test_version_mayor_con_delta_vacio_emite_igualmente(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.data["version"] == 2
    assert event.data["upserts"] == []
    assert event.data["removed"] == []
    assert hub.last_sent_version == 2


async def test_no_relee_antes_de_250_ms_desde_la_anterior(world) -> None:
    registry, reader, fake_time = world
    reader.readings[USER] = _reading(1, {})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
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
    hub = await _connect(registry, USER, subscriber)

    original = reader.read_user

    async def read_and_change(user_id, *, previous_rows, previous_bulk_ids):
        reading = await original(
            user_id, previous_rows=previous_rows, previous_bulk_ids=previous_bulk_ids
        )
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
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    reader.fail_reads = 1
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.data["version"] == 2
    assert RETRY_AFTER_FAILURE_SECONDS in fake_time.sleeps


async def test_fallos_seguidos_de_lectura_espaciaran_cada_vez_mas(world) -> None:
    registry, reader, fake_time = world
    reader.readings[USER] = _reading(1, {})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    reader.fail_reads = 3
    hub.mark_dirty()
    await subscriber.next()

    assert [s for s in fake_time.sleeps if s >= RETRY_AFTER_FAILURE_SECONDS] == [2.0, 4.0, 8.0]


def test_retry_delay_crece_tiene_tope_y_reparte_con_jitter() -> None:
    assert [retry_delay(n, lambda: 1.0) for n in (1, 2, 3, 4, 5, 6)] == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    assert retry_delay(1, lambda: 0.0) == RETRY_AFTER_FAILURE_SECONDS / 2
    assert retry_delay(10_000, lambda: 1.0) == RETRY_MAX_SECONDS
    assert retry_delay(10_000, lambda: 0.0) == RETRY_MAX_SECONDS / 2


async def test_un_suscriptor_que_falla_no_impide_entregar_a_los_demas(world) -> None:
    registry, reader, _ = world

    class Broken:
        def deliver(self, event: HubEvent) -> None:
            raise RuntimeError("cola rota")

    reader.readings[USER] = _reading(1, {})
    good = QueueSubscriber()
    hub = await registry.subscribe(USER, Broken())
    await _connect(registry, USER, good)
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    hub.mark_dirty()

    assert (await good.next()).data["version"] == 2


async def test_avisos_agrupados_una_sola_comparacion(world) -> None:
    registry, reader, fake_time = world
    reader.readings[USER] = _reading(1, {})
    subscriber = QueueSubscriber()
    await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})

    registry.notify_downloads_changed()
    await subscriber.next()
    assert len(reader.version_calls) == 1

    # Un chorro de avisos dentro de los 250 ms siguientes: una sola comparación más.
    reader.readings[USER] = _reading(3, {KEY_A: _row("a", "downloading")})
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
    await _connect(registry, USER, first)
    await _connect(registry, OTHER_USER, second)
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


async def test_si_falla_la_consulta_de_versiones_se_reintenta_con_espera_creciente(world) -> None:
    registry, reader, fake_time = world
    reader.readings[USER] = _reading(1, {})
    reader.readings[OTHER_USER] = _reading(1, {})
    first, second = QueueSubscriber(), QueueSubscriber()
    await _connect(registry, USER, first)
    await _connect(registry, OTHER_USER, second)
    reader.read_calls.clear()
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})
    reader.fail_versions = True

    registry.notify_downloads_changed()
    await _settle()

    # Ni una sola relectura completa mientras la consulta de versiones falla.
    assert reader.read_calls == []
    assert len(reader.version_calls) >= 3
    assert [s for s in fake_time.sleeps if s >= 2.0][:3] == [2.0, 4.0, 8.0]

    reader.fail_versions = False
    assert (await first.next()).data["version"] == 2
    await _settle()
    # El otro usuario no cambió de versión: no se releyó.
    assert [call[0] for call in reader.read_calls] == [USER]
    assert second.events.empty()


async def test_la_reconexion_pasa_por_la_comparacion_de_versiones(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {})
    reader.readings[OTHER_USER] = _reading(1, {})
    first, second = QueueSubscriber(), QueueSubscriber()
    await _connect(registry, USER, first)
    await _connect(registry, OTHER_USER, second)
    reader.read_calls.clear()
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")})

    registry.notify_downloads_changed()  # lo que hace `on_reconnect`

    assert (await first.next()).data["version"] == 2
    await _settle()
    assert len(reader.version_calls) == 1
    assert [call[0] for call in reader.read_calls] == [USER]


async def test_las_relecturas_simultaneas_de_hubs_tienen_tope(world) -> None:
    registry, reader, _ = world
    users = [uuid.UUID(int=1000 + n) for n in range(MAX_CONCURRENT_HUB_READS * 3)]
    for user in users:
        reader.readings[user] = _reading(1, {})

    await asyncio.wait_for(
        asyncio.gather(*(registry.subscribe(user, QueueSubscriber()) for user in users)), TIMEOUT
    )

    assert reader.max_running == MAX_CONCURRENT_HUB_READS


async def test_al_irse_el_ultimo_suscriptor_se_descartan_hub_y_estado(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a")})
    first, second = QueueSubscriber(), QueueSubscriber()
    hub = await _connect(registry, USER, first)
    await _connect(registry, USER, second)

    registry.unsubscribe(USER, first)
    assert registry.hub_of(USER) is hub  # queda uno
    registry.unsubscribe(USER, second)
    assert registry.hub_of(USER) is None
    assert len(registry) == 0

    # Un stream nuevo del mismo usuario empieza sin foto previa.
    fresh = await registry.subscribe(USER, QueueSubscriber())
    assert fresh is not hub


async def test_darse_de_baja_dos_veces_es_idempotente(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {})
    first, second = QueueSubscriber(), QueueSubscriber()
    hub = await _connect(registry, USER, first)
    await _connect(registry, USER, second)

    registry.unsubscribe(USER, first)
    registry.unsubscribe(USER, first)
    assert registry.hub_of(USER) is hub
    assert hub.subscriber_count == 1
    registry.unsubscribe(USER, second)
    registry.unsubscribe(USER, second)
    assert registry.hub_of(USER) is None


async def test_una_alta_que_falla_no_deja_hub_ni_suscriptor(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {})
    reader.fail_reads = 1

    with pytest.raises(RuntimeError):
        await registry.subscribe(USER, QueueSubscriber())

    assert registry.hub_of(USER) is None


async def test_la_tarea_cancelada_sale_de_la_coleccion_y_el_hub_se_libera(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    hub_ref = weakref.ref(hub)
    del hub

    registry.unsubscribe(USER, subscriber)
    del subscriber
    await _settle()
    gc.collect()

    assert registry._closing == set()
    assert hub_ref() is None


async def test_alta_atomica_el_existente_recibe_el_changed_y_el_nuevo_solo_su_foto(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(10, {KEY_A: _row("a")})
    existing, newcomer = QueueSubscriber(), QueueSubscriber()
    await _connect(registry, USER, existing)

    reader.readings[USER] = _reading(
        12, {KEY_A: _row("a"), KEY_B: _row("b")}, bulks={"bulk-1": {"id": "bulk-1"}}
    )
    await registry.subscribe(USER, newcomer)

    (changed,) = existing.drain()
    assert changed.type == "downloads.changed"
    assert changed.data["version"] == 12
    assert changed.data["upserts"] == [_row("b")]
    (snapshot,) = newcomer.drain()
    assert snapshot.type == "downloads.snapshot"
    assert snapshot.data == {
        "version": 12,
        "rows": [_row("a"), _row("b")],
        "summary": {"queued": 2},
        "bulks": [{"id": "bulk-1"}],
        "paused_by_you": False,
    }

    # Desde la foto del nuevo, los cambios son diferencias respecto a ella.
    reader.readings[USER] = _reading(13, {KEY_A: _row("a")}, removed_row_states={KEY_B: "available"})
    registry.hub_of(USER).mark_dirty()  # type: ignore[union-attr]
    for subscriber in (existing, newcomer):
        event = await subscriber.next()
        assert event.type == "downloads.changed"
        assert event.data["version"] == 13


async def test_alta_con_la_misma_version_no_manda_changed_a_nadie(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(10, {KEY_A: _row("a")})
    existing = QueueSubscriber()
    await _connect(registry, USER, existing)

    newcomer = QueueSubscriber()
    await registry.subscribe(USER, newcomer)

    assert existing.drain() == []
    assert [event.type for event in newcomer.drain()] == ["downloads.snapshot"]


async def test_progreso_solo_al_hub_con_la_fila_downloading_de_ese_job(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(
        1, {KEY_A: _downloading_row("a")}, open_attempts={JOB: 1}
    )
    reader.readings[OTHER_USER] = _reading(1, {KEY_B: _row("b")})
    own, other = QueueSubscriber(), QueueSubscriber()
    await _connect(registry, USER, own)
    await _connect(registry, OTHER_USER, other)

    registry.notify_progress(_notice(1, done=250))

    (event,) = own.drain()
    assert event.type == "download.progress"
    assert event.data == {
        "job_id": str(JOB),
        "track_id": "a",
        "external_video_id": "vid",
        "variant_key": "default",
        "attempt": 1,
        "progress_seq": 1,
        "phase": "fetching",
        "bytes_done": 250,
        "bytes_total": 1000,
        "percent": 25.0,
        "speed_bps": None,
        "eta_s": None,
    }
    assert other.drain() == []


async def test_m16_el_evento_de_progreso_lleva_velocidad_y_eta(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _downloading_row("a")}, open_attempts={JOB: 1})
    own = QueueSubscriber()
    await _connect(registry, USER, own)

    registry.notify_progress(_notice(1, done=250, speed_bps=100))

    (event,) = own.drain()
    assert event.data["speed_bps"] == 100
    assert event.data["eta_s"] == 8  # ceil(750 / 100) = 7.5 -> 8


def _reading_of_real_job(
    requester_state: RequesterState, *, version: int = 1
) -> DownloadsReading:
    """Lectura armada con la fusión y los cuerpos reales (las mismas piezas que
    `DownloadsFeedReader`) para un job `downloading` compartido, visto por un
    usuario cuya solicitud está en `requester_state`."""
    snapshot = OwnDownloadSnapshot(
        job_id=JOB,
        track_id=TRACK,
        variant_key="default",
        state=JobState.DOWNLOADING,
        phase=JobPhase.FETCHING,
        bytes_done=10,
        bytes_total=1000,
        failure_reason=None,
        requester_state=requester_state,
    )
    rows = merge_download_rows(live_jobs=[snapshot], batch_items=[], open_picks=[], failed_jobs=[])
    bodies = download_row_bodies(rows, track_metadata={}, job_attempts={}, progress_cache=None)
    return DownloadsReading(
        version=version,
        rows={row_key(row): body for row, body in zip(rows, bodies, strict=True)},
        summary=download_summary_body(rows),
        bulks={},
        live_bulk_ids=frozenset(),
        removed_row_states={},
        open_attempts={JOB: 1} if rows[0].row_state is DownloadRowState.DOWNLOADING else {},
    )


async def test_d233_progreso_solo_al_usuario_cuya_solicitud_esta_activa(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading_of_real_job(RequesterState.ACTIVE)
    reader.readings[OTHER_USER] = _reading_of_real_job(RequesterState.PAUSED)
    active, paused = QueueSubscriber(), QueueSubscriber()
    await _connect(registry, USER, active)
    await _connect(registry, OTHER_USER, paused)

    registry.notify_progress(_notice(1, done=250))

    assert [event.type for event in active.drain()] == ["download.progress"]
    assert paused.drain() == []
    # La foto del pausado (la misma lectura que `_snapshot_event` serializa) es la
    # de D-233: en cola, sin fase ni progreso.
    (row,) = reader.readings[OTHER_USER].rows.values()
    assert row["row_state"] == "queued"
    assert row["state"] == "queued"
    for key in ("phase", "attempt", "progress_seq", "bytes_total", "percent"):
        assert row[key] is None, key
    assert row["bytes_done"] == 0


async def test_m16_job_marcado_paused_by_you_no_emite_progreso_ni_velocidad(world) -> None:
    registry, reader, _ = world
    # La fila sigue `downloading` (como si `_live_job_of` fuera laxo): sólo la
    # marca de pausa del usuario debe impedir el evento.
    reader.readings[USER] = _reading(
        1, {KEY_A: _downloading_row("a")}, open_attempts={JOB: 1}, paused_by_you=True
    )
    own = QueueSubscriber()
    await _connect(registry, USER, own)

    registry.notify_progress(_notice(1, done=250, speed_bps=100))

    assert own.drain() == []


async def test_progreso_de_un_job_fuera_del_conjunto_no_llega(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _downloading_row("a")}, open_attempts={JOB: 1})
    own = QueueSubscriber()
    await _connect(registry, USER, own)

    registry.notify_progress(_notice(1, job=OTHER_JOB))

    assert own.drain() == []


async def test_progreso_de_otro_intento_o_de_una_fila_no_downloading_no_llega(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(
        1, {KEY_A: _downloading_row("a"), KEY_B: _row("b")}, open_attempts={JOB: 2}
    )
    own = QueueSubscriber()
    await _connect(registry, USER, own)

    registry.notify_progress(_notice(1, attempt=1))  # el abierto es el 2
    registry.notify_progress(_notice(2, attempt=3))

    assert own.drain() == []


async def test_progreso_no_retrocede_ni_repite(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _downloading_row("a")}, open_attempts={JOB: 1})
    own = QueueSubscriber()
    await _connect(registry, USER, own)

    registry.notify_progress(_notice(5, done=500))
    registry.notify_progress(_notice(5, done=500))  # repetido
    registry.notify_progress(_notice(6, done=100))  # bytes por debajo de lo conocido

    assert [e.data["progress_seq"] for e in own.drain()] == [5]


async def test_el_conjunto_de_jobs_se_reconstruye_en_cada_relectura(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _downloading_row("a")}, open_attempts={JOB: 1})
    own = QueueSubscriber()
    hub = await _connect(registry, USER, own)

    # El job termina: la fila ya no está `downloading`.
    reader.readings[USER] = _reading(2, {KEY_A: _row("a", "available")})
    hub.mark_dirty()
    assert (await own.next()).type == "downloads.changed"

    registry.notify_progress(_notice(1))
    assert own.drain() == []

    # Y un job nuevo entra en el conjunto con la foto siguiente.
    reader.readings[USER] = _reading(
        3, {KEY_B: _downloading_row("b", OTHER_JOB)}, open_attempts={OTHER_JOB: 1}
    )
    hub.mark_dirty()
    await own.next()
    registry.notify_progress(_notice(1, job=OTHER_JOB))
    assert [e.type for e in own.drain()] == ["download.progress"]


async def test_el_progreso_no_cuenta_como_cambio_de_fila(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _downloading_row("a")}, open_attempts={JOB: 1})
    own = QueueSubscriber()
    hub = await _connect(registry, USER, own)

    moved = {**_downloading_row("a"), "bytes_done": 700, "percent": 70.0, "progress_seq": 9}
    reader.readings[USER] = _reading(2, {KEY_A: moved}, open_attempts={JOB: 1})
    hub.mark_dirty()
    event = await own.next()

    assert event.data["upserts"] == []


async def test_la_muerte_inesperada_de_la_tarea_se_registra_solo_con_el_tipo(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken_clock() -> float:
        raise RuntimeError("secreto-de-conexion")

    reader = FakeReader()
    reader.readings[USER] = _reading(1, {})
    registry = HubRegistry(reader=reader, clock=broken_clock)
    try:
        with caplog.at_level(logging.ERROR, logger="melora.realtime.hub"):
            hub = await registry.subscribe(USER, QueueSubscriber())
            hub.mark_dirty()
            await _settle()
    finally:
        await asyncio.wait_for(registry.shutdown(), TIMEOUT)

    messages = [record.getMessage() for record in caplog.records]
    assert any("RuntimeError" in message for message in messages)
    assert not any("secreto-de-conexion" in message for message in messages)


async def test_ninguna_tarea_del_hub_queda_viva_tras_shutdown() -> None:
    reader = FakeReader()
    reader.readings[USER] = _reading(1, {})
    reader.readings[OTHER_USER] = _reading(1, {})
    registry = HubRegistry(reader=reader)
    await registry.subscribe(USER, QueueSubscriber())
    await registry.subscribe(OTHER_USER, QueueSubscriber())
    registry.notify_downloads_changed()
    await asyncio.wait_for(registry.shutdown(), TIMEOUT)

    leftovers = [
        task.get_name()
        for task in asyncio.all_tasks()
        if task.get_name() in {"realtime-user-hub", "realtime-hub-checker"} and not task.done()
    ]
    assert leftovers == []


async def test_solo_paused_by_you_cambia_emite_changed_y_snapshot_con_la_bandera(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)

    # Pausa sin solicitudes: ninguna fila cambia, sube la versión (trigger 0035).
    reader.readings[USER] = _reading(2, {KEY_A: _row("a")}, paused_by_you=True)
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.type == "downloads.changed"
    assert event.data["upserts"] == []
    assert event.data["removed"] == []
    assert event.data["paused_by_you"] is True

    newcomer = QueueSubscriber()
    await asyncio.wait_for(registry.subscribe(USER, newcomer), TIMEOUT)
    snapshot = await newcomer.next()
    assert snapshot.type == "downloads.snapshot"
    assert snapshot.data["paused_by_you"] is True


async def test_un_aviso_del_planificador_con_alta_en_la_ventana_llega_a_los_antiguos(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(5, {KEY_A: {**_row("a"), "queue_wait": None}})
    existing = QueueSubscriber()
    await _connect(registry, USER, existing)

    slowed = {**_row("a"), "queue_wait": "slowed_down"}
    reader.readings[USER] = _reading(5, {KEY_A: slowed})
    newcomer = QueueSubscriber()
    await registry.subscribe(USER, newcomer)

    (changed,) = existing.drain()
    assert changed.type == "downloads.changed"
    assert changed.data["version"] == 5
    assert changed.data["upserts"] == [slowed]
    assert [event.type for event in newcomer.drain()] == ["downloads.snapshot"]


async def test_misma_version_y_solo_progreso_cambiado_no_emite(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(5, {KEY_A: _downloading_row("a")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(5, {KEY_A: {**_downloading_row("a"), "bytes_done": 500}})
    hub.mark_dirty()
    await _settle()

    assert subscriber.events.empty()
    assert len(reader.read_calls) == 2


async def test_misma_version_y_lote_cerrado_ya_enviado_no_emite(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(1, {}, bulks={"bulk-1": {"id": "bulk-1", "state": "active"}})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    closed = _reading(
        2,
        {},
        bulks={"bulk-1": {"id": "bulk-1", "state": "completed"}},
        live_bulk_ids=frozenset(),
    )
    reader.readings[USER] = closed
    hub.mark_dirty()
    assert (await subscriber.next()).data["version"] == 2

    reader.readings[USER] = closed
    hub.mark_dirty()
    await _settle()

    assert subscriber.events.empty()
    assert len(reader.read_calls) == 3


async def test_misma_version_y_una_fila_que_sale_emite_removed(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(5, {KEY_A: _row("a"), KEY_B: _row("b")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = _reading(5, {KEY_B: _row("b")}, removed_row_states={KEY_A: "available"})
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.data["version"] == 5
    assert event.data["upserts"] == []
    assert [item["track_id"] for item in event.data["removed"]] == ["a"]


async def test_misma_version_y_solo_summary_cambiado_emite(world) -> None:
    registry, reader, _ = world
    reader.readings[USER] = _reading(5, {KEY_A: _row("a")})
    subscriber = QueueSubscriber()
    hub = await _connect(registry, USER, subscriber)
    reader.readings[USER] = dataclasses.replace(
        _reading(5, {KEY_A: _row("a")}), summary={"queued": 0, "downloading": 1}
    )
    hub.mark_dirty()
    event = await subscriber.next()

    assert event.data["version"] == 5
    assert event.data["upserts"] == []
    assert event.data["summary"] == {"queued": 0, "downloading": 1}
