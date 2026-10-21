"""Hub por usuario de «mis descargas» (M19 S8b, spec m19 §1.5, SA-3 de R6).

Un `UserHub` vive mientras el usuario tenga algún suscriptor. Guarda lo último
que envió (versión, filas por clave de `merge_download_rows`, lotes) y, cuando
está sucio, relee, compara y entrega un `downloads.changed` a sus suscriptores.

Quién marca sucio:

- `HubRegistry.notify_downloads_changed()` (aviso `melora_downloads`, vacío).
  Los avisos se **agrupan**: como mucho una comparación de versiones cada
  `MIN_INTERVAL_SECONDS`, con una sola consulta para todos los hubs, así que un
  chorro de avisos falsos o una reconexión no multiplican las lecturas (SA-3).
- `HubRegistry.mark_all_dirty()` (reconexión de la escucha): se pudieron perder
  avisos, no hay versión que comparar.

El hub no conoce HTTP ni SQL: lee a través de un `DownloadsReader` inyectado
(`interfaces/http/downloads_feed_reader.py`) y entrega por `Subscriber.deliver`,
que S9 conectará a la cola acotada de cada stream. Relojes y esperas son
inyectables para probar los 250 ms sin esperarlos.

Decisiones propias de esta pieza (el spec no las fija):

- Una relectura cuya versión supera la última enviada **siempre** emite, aunque
  el delta de filas esté vacío: lleva `summary` y `bulks`, y sube el suelo de
  versión del cliente. Sin esto la versión enviada no avanzaría y cada aviso
  volvería a marcar sucio al hub.
- `bulks` es la lista releída completa (los activos más los de la última foto),
  no una diferencia: el cliente no tiene noción de «lote retirado».
- Un hub sin foto previa (nadie llamó a `snapshot()`) la toma en su primera
  relectura y no emite nada: sin base no hay `removed` correcto.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from melora.realtime.downloads_delta import RowBody, RowKey, compute_delta

logger = logging.getLogger(__name__)

MIN_INTERVAL_SECONDS = 0.25
# Tras un fallo de lectura (base caída) se espera más que el intervalo mínimo
# para no martillear la base cuatro veces por segundo y por hub.
RETRY_AFTER_FAILURE_SECONDS = 2.0

DOWNLOADS_CHANGED = "downloads.changed"

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class HubEvent:
    type: str
    data: dict[str, object]


class Subscriber(Protocol):
    def deliver(self, event: HubEvent) -> None:
        """Recibe un evento. No debe bloquear ni lanzar: S9 lo implementa
        encolando en una cola acotada."""


@dataclass(frozen=True, slots=True)
class DownloadsReading:
    """Una relectura consistente (una sola transacción de §1.2)."""

    version: int
    rows: Mapping[RowKey, RowBody]
    summary: dict[str, int]
    #: `id del lote -> cuerpo`: los activos más los de la foto anterior.
    bulks: Mapping[str, dict[str, object]]
    #: `row_state` de las filas de la foto anterior que ya no están.
    removed_row_states: Mapping[RowKey, str]


class DownloadsReader(Protocol):
    async def read_user(
        self,
        user_id: uuid.UUID,
        *,
        previous_rows: Mapping[RowKey, RowBody],
        previous_bulk_ids: Collection[str],
    ) -> DownloadsReading: ...

    async def read_versions(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]: ...


@dataclass(slots=True)
class _SentState:
    version: int
    rows: Mapping[RowKey, RowBody]
    bulk_ids: frozenset[str]


class UserHub:
    def __init__(
        self,
        user_id: uuid.UUID,
        reader: DownloadsReader,
        *,
        clock: Clock = time.monotonic,
        sleep: Sleep = asyncio.sleep,
        min_interval_seconds: float = MIN_INTERVAL_SECONDS,
    ) -> None:
        self.user_id = user_id
        self._reader = reader
        self._clock = clock
        self._sleep = sleep
        self._min_interval_seconds = min_interval_seconds
        self._subscribers: list[Subscriber] = []
        self._sent: _SentState | None = None
        self._dirty = asyncio.Event()
        self._reading_lock = asyncio.Lock()
        self._last_read_at: float | None = None
        self._task = asyncio.create_task(self._run(), name="realtime-user-hub")

    @property
    def last_sent_version(self) -> int | None:
        return None if self._sent is None else self._sent.version

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def add_subscriber(self, subscriber: Subscriber) -> None:
        self._subscribers.append(subscriber)

    def remove_subscriber(self, subscriber: Subscriber) -> None:
        self._subscribers.remove(subscriber)

    def mark_dirty(self) -> None:
        self._dirty.set()

    def needs_reread(self, stored_version: int | None) -> bool:
        """Si la versión de la base supera la última enviada (o aún no hay foto)."""
        if self._sent is None:
            return True
        return stored_version is not None and stored_version > self._sent.version

    async def snapshot(self) -> DownloadsReading:
        """Relee y fija esa lectura como lo último enviado. Es la foto de un
        stream nuevo (S8c): desde aquí los `downloads.changed` son diferencias
        respecto a ella."""
        async with self._reading_lock:
            reading = await self._read()
            if self._sent is None or reading.version >= self._sent.version:
                self._remember(reading)
            return reading

    async def refresh(self) -> HubEvent | None:
        """Relee y devuelve el `downloads.changed` correspondiente, o `None` si
        la versión no supera la última enviada (o aún no había foto)."""
        async with self._reading_lock:
            previous = self._sent
            reading = await self._read()
            if previous is None:
                self._remember(reading)
                return None
            if reading.version <= previous.version:
                return None
            delta = compute_delta(previous.rows, reading.rows, reading.removed_row_states)
            self._remember(reading)
            return HubEvent(
                type=DOWNLOADS_CHANGED,
                data={
                    "version": reading.version,
                    "upserts": delta.upserts,
                    "removed": delta.removed,
                    "bulks": list(reading.bulks.values()),
                    "summary": reading.summary,
                },
            )

    def cancel(self) -> "asyncio.Task[None]":
        """Pide parar la tarea y la devuelve para que quien cierre pueda esperarla."""
        self._task.cancel()
        return self._task

    async def _read(self) -> DownloadsReading:
        previous = self._sent
        return await self._reader.read_user(
            self.user_id,
            previous_rows={} if previous is None else previous.rows,
            previous_bulk_ids=frozenset() if previous is None else previous.bulk_ids,
        )

    def _remember(self, reading: DownloadsReading) -> None:
        self._sent = _SentState(
            version=reading.version,
            rows=reading.rows,
            bulk_ids=frozenset(reading.bulks),
        )

    async def _run(self) -> None:
        while True:
            await self._dirty.wait()
            if self._last_read_at is not None:
                remaining = self._last_read_at + self._min_interval_seconds - self._clock()
                if remaining > 0:
                    await self._sleep(remaining)
            # Se limpia justo antes de releer: un cambio que llegue durante la
            # relectura vuelve a marcar y se atiende en la vuelta siguiente.
            self._dirty.clear()
            self._last_read_at = self._clock()
            try:
                event = await self.refresh()
            except Exception as exc:
                logger.warning("Relectura del hub fallida (%s)", type(exc).__name__)
                self._dirty.set()
                await self._sleep(RETRY_AFTER_FAILURE_SECONDS)
                continue
            if event is not None:
                self._deliver(event)

    def _deliver(self, event: HubEvent) -> None:
        for subscriber in tuple(self._subscribers):
            try:
                subscriber.deliver(event)
            except Exception as exc:
                logger.warning("Un suscriptor falló al recibir un evento (%s)", type(exc).__name__)


@dataclass(slots=True)
class HubRegistry:
    reader: DownloadsReader
    clock: Clock = time.monotonic
    sleep: Sleep = asyncio.sleep
    min_interval_seconds: float = MIN_INTERVAL_SECONDS
    _hubs: dict[uuid.UUID, UserHub] = field(default_factory=dict)
    _closing: list["asyncio.Task[None]"] = field(default_factory=list)
    _notice_pending: bool = False
    _last_check_at: float | None = None
    _checker: "asyncio.Task[None] | None" = None

    def __len__(self) -> int:
        return len(self._hubs)

    def hub_of(self, user_id: uuid.UUID) -> UserHub | None:
        return self._hubs.get(user_id)

    def subscribe(self, user_id: uuid.UUID, subscriber: Subscriber) -> UserHub:
        hub = self._hubs.get(user_id)
        if hub is None:
            hub = UserHub(
                user_id,
                self.reader,
                clock=self.clock,
                sleep=self.sleep,
                min_interval_seconds=self.min_interval_seconds,
            )
            self._hubs[user_id] = hub
        hub.add_subscriber(subscriber)
        return hub

    def unsubscribe(self, user_id: uuid.UUID, subscriber: Subscriber) -> None:
        """Al irse el último suscriptor se descartan el hub y su último estado."""
        hub = self._hubs.get(user_id)
        if hub is None:
            return
        hub.remove_subscriber(subscriber)
        if hub.subscriber_count == 0:
            del self._hubs[user_id]
            self._closing.append(hub.cancel())

    def mark_all_dirty(self) -> None:
        for hub in self._hubs.values():
            hub.mark_dirty()

    def notify_downloads_changed(self) -> None:
        """Aviso `melora_downloads`. Síncrono (lo llama el listener): sólo anota
        y despierta la tarea que agrupa."""
        if not self._hubs:
            return
        self._notice_pending = True
        if self._checker is None:
            self._checker = asyncio.create_task(self._run_checker(), name="realtime-hub-checker")

    async def check_versions(self) -> None:
        """Una consulta para todos los hubs conectados; marca sucio los que
        tienen una versión mayor que la última enviada."""
        user_ids = list(self._hubs)
        if not user_ids:
            return
        try:
            versions = await self.reader.read_versions(user_ids)
        except Exception as exc:
            logger.warning("No se pudieron leer las versiones de descargas (%s)", type(exc).__name__)
            self.mark_all_dirty()
            return
        for user_id in user_ids:
            hub = self._hubs.get(user_id)
            if hub is not None and hub.needs_reread(versions.get(user_id)):
                hub.mark_dirty()

    async def shutdown(self) -> None:
        checker = self._checker
        if checker is not None:
            checker.cancel()
        for hub in self._hubs.values():
            self._closing.append(hub.cancel())
        self._hubs.clear()
        pending = [task for task in (*self._closing, checker) if task is not None]
        self._closing.clear()
        for task in pending:
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def _run_checker(self) -> None:
        try:
            while self._notice_pending:
                if self._last_check_at is not None:
                    remaining = self._last_check_at + self.min_interval_seconds - self.clock()
                    if remaining > 0:
                        await self.sleep(remaining)
                self._notice_pending = False
                self._last_check_at = self.clock()
                await self.check_versions()
        finally:
            self._checker = None
