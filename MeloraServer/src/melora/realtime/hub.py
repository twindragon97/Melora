"""Hub por usuario de «mis descargas» (M19 S8b/S8c, spec m19 §1.5, SA-3 de R6).

Un `UserHub` vive mientras el usuario tenga algún suscriptor. Guarda lo último
que envió (versión, filas por clave de `merge_download_rows`, lotes vivos) y,
cuando está sucio, relee, compara y entrega un `downloads.changed` a sus
suscriptores.

Quién marca sucio:

- `HubRegistry.notify_downloads_changed()` (aviso `melora_downloads`, vacío, y
  también la reconexión de la escucha). Los avisos se **agrupan**: como mucho
  una comparación de versiones cada `MIN_INTERVAL_SECONDS`, con una sola
  consulta para todos los hubs, así que un chorro de avisos falsos o una
  reconexión no multiplican las lecturas (SA-3). Si la consulta de versiones
  falla se reintenta con espera creciente, con jitter y con tope; no se marca
  todo sucio (R11-M1).
- Las relecturas de todos los hubs comparten un semáforo
  (`MAX_CONCURRENT_HUB_READS`), muy por debajo del pool de conexiones.

El hub no conoce HTTP ni SQL: lee a través de un `DownloadsReader` inyectado
(`interfaces/http/downloads_feed_reader.py`) y entrega por `Subscriber.deliver`,
que cada stream de `GET /events` implementa con `StreamQueue` (S9a). Relojes y esperas son
inyectables para probar los 250 ms sin esperarlos.

Decisiones propias de esta pieza (el spec no las fija):

- Una relectura cuya versión supera la última enviada **siempre** emite, aunque
  el delta de filas esté vacío: lleva `summary` y `bulks`, y sube el suelo de
  versión del cliente. Sin esto la versión enviada no avanzaría y cada aviso
  volvería a marcar sucio al hub.
- `bulks` es la lista releída completa (los activos más los de la última foto),
  no una diferencia: el cliente no tiene noción de «lote retirado». De la foto
  sólo se arrastran los lotes **vivos**: uno cerrado se envía una vez, en estado
  cerrado, y se descarta (R11-B2).
- El progreso no entra en la comparación del delta (ver `PROGRESS_FIELDS`): va
  por `download.progress`.
- Una suscripción es atómica bajo el lock de lectura del hub: relee, manda el
  `downloads.changed` a los que ya estaban, añade al nuevo y le manda su
  `downloads.snapshot`. El nuevo nunca ve un `changed` antes de su foto.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from melora.acquisition.models import JobPhase, JobState

if TYPE_CHECKING:
    from melora.acquisition.admin_queue import AdminQueueSnapshot
    from melora.realtime.admin_account_hub import AccountBodyReader, AdminAccountHub
    from melora.realtime.admin_queue_hub import AdminQueueHub
from melora.acquisition.progress_projection import project_job_progress
from melora.realtime.downloads_delta import RowBody, RowKey, compute_delta
from melora.media.artwork_interest import ArtworkInterest
from melora.realtime.admin_account_interest import AdminAccountInterest
from melora.realtime.admin_queue_interest import AdminQueueInterest
from melora.identity.account_events_notify import (
    EVENT_PERMISSIONS_CHANGED,
    EVENT_SESSION_REVOKED,
    EVENT_STATUS_CHANGED,
)
from melora.lastfm.personalization_notify import SCOPE_ALL
from melora.realtime.listener import (
    AccountLinkChange,
    AccountEvent,
    ArtworkChange,
    ImportChange,
    LovedSyncChange,
    MixInvalidation,
    PersonalizationChange,
    ProgressNotice,
)

logger = logging.getLogger(__name__)

#: Elementos por evento `artwork.changed` (spec m27 §2.5): ~450 B cada uno, muy por debajo del
#: tope de 64 KiB del cliente.
ARTWORK_ITEMS_PER_EVENT = 50
_FINAL_ARTWORK_STATES = frozenset({"available", "unavailable"})

MIN_INTERVAL_SECONDS = 0.25
#: Los avisos `melora_scheduler` marcan sucios los hubs de usuario como mucho una vez por ventana.
SCHEDULER_COALESCE_SECONDS = 1.0
# Tras un fallo de lectura (base caída) la espera crece desde aquí hasta el
# tope, con jitter, para no martillear la base ni sincronizar a los hubs.
RETRY_AFTER_FAILURE_SECONDS = 2.0
RETRY_MAX_SECONDS = 30.0
_RETRY_MAX_DOUBLINGS = 10
# Relecturas de hub simultáneas en todo el proceso: muy por debajo del pool de
# conexiones, que comparte con las peticiones HTTP.
MAX_CONCURRENT_HUB_READS = 4

DOWNLOADS_CHANGED = "downloads.changed"
DOWNLOADS_SNAPSHOT = "downloads.snapshot"
DOWNLOAD_PROGRESS = "download.progress"
#: Efímero y sin repetición (ADR-0009, enmienda): quien lo pierde recurre a la renovación.
ARTWORK_CHANGED = "artwork.changed"
#: Aviso de que una importación de playlist cambió (spec m20 §1.9): sólo ids y estado, el
#: cliente relee con su sesión. Efímero como `artwork.changed`; al reconectar relee `?active=true`.
PLAYLIST_IMPORT_CHANGED = "playlist_import.changed"
#: Aviso de que la vinculación de una cuenta externa cambió (spec m21 §2.8). Sin datos de la
#: cuenta: `state` es una pista y el cliente relee. Efímero; al reconectar el cliente relee.
ACCOUNT_LINK_CHANGED = "account.link_changed"
ACCOUNT_LINK_PROVIDER_LASTFM = "lastfm"
LASTFM_SCROBBLING_CHANGED = "lastfm.scrobbling_changed"
#: Cambio de la sincronización de loved (M22b S7-5): `{state}` releído de la base, sin `user_id`.
#: Efímero; el cliente relee `GET .../lastfm` al reconectar.
LASTFM_LOVED_SYNC_CHANGED = "lastfm.loved_sync.changed"
#: Cambio del estado publicado de personalización (M23a S13): `{state, reason_code}` releído de la
#: base, sin `user_id`. Efímero; el cliente relee `GET .../lastfm` al reconectar.
PERSONALIZATION_STATUS_CHANGED = "personalization.status_changed"
PERSONALIZATION_INVALIDATED = "personalization.invalidated"

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]
Jitter = Callable[[], float]


def retry_delay(failures: int, jitter: Jitter) -> float:
    """Espera tras el fallo número `failures` (>= 1): se duplica desde
    `RETRY_AFTER_FAILURE_SECONDS` hasta `RETRY_MAX_SECONDS`, y `jitter()` (en
    [0, 1)) la reparte entre la mitad y el total."""
    doublings = min(max(failures - 1, 0), _RETRY_MAX_DOUBLINGS)
    base = min(RETRY_MAX_SECONDS, RETRY_AFTER_FAILURE_SECONDS * 2**doublings)
    return base * (0.5 + 0.5 * jitter())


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
    #: Los lotes de `bulks` que siguen vivos; sólo esos se arrastran a la
    #: lectura siguiente.
    live_bulk_ids: frozenset[str]
    #: `row_state` de las filas de la foto anterior que ya no están.
    removed_row_states: Mapping[RowKey, str]
    #: Intento abierto en la base de cada job de una fila `downloading`: con él
    #: se valida un aviso de progreso (SA-1) sin releer.
    open_attempts: Mapping[uuid.UUID, int] = field(default_factory=dict)
    #: `user_scheduler_state.paused_at IS NOT NULL` en la misma foto; viaja en
    #: `snapshot` y `changed` para que otro dispositivo cambie la etiqueta sin
    #: esperar a la lectura de respaldo.
    paused_by_you: bool = False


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
    live_bulk_ids: frozenset[str]
    summary: Mapping[str, object]
    #: Cuerpos de los lotes vivos; los cerrados se envían una vez y no cuentan.
    live_bulks: Mapping[str, dict[str, object]]
    paused_by_you: bool


@dataclass(slots=True)
class _LiveJob:
    """Lo último que se sabe de un job propio en `downloading`, para validar y
    reserializar su progreso. Se reconstruye entero en cada foto."""

    track_id: str | None
    external_video_id: str | None
    variant_key: str | None
    attempt: int | None
    bytes_done: int
    bytes_total: int | None
    phase: JobPhase | None
    progress_seq: int | None
    #: El usuario tiene sus descargas en «Paused by you» en esta foto.
    is_paused_by_you: bool = False


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _optional_int(value: object) -> int | None:
    return value if type(value) is int else None


def _live_job_of(
    body: RowBody, open_attempts: Mapping[uuid.UUID, int], *, is_paused_by_you: bool = False
) -> tuple[uuid.UUID, _LiveJob] | None:
    if body.get("row_state") != "downloading" or body.get("state") != JobState.DOWNLOADING.value:
        return None
    try:
        job_id = uuid.UUID(str(body.get("job_id")))
    except ValueError:
        return None
    try:
        phase: JobPhase | None = JobPhase(body.get("phase"))
    except ValueError:
        phase = None
    return job_id, _LiveJob(
        track_id=_optional_text(body.get("track_id")),
        external_video_id=_optional_text(body.get("external_video_id")),
        variant_key=_optional_text(body.get("variant_key")),
        attempt=open_attempts.get(job_id),
        bytes_done=_optional_int(body.get("bytes_done")) or 0,
        bytes_total=_optional_int(body.get("bytes_total")),
        phase=phase,
        progress_seq=_optional_int(body.get("progress_seq")),
        is_paused_by_you=is_paused_by_you,
    )


def _changed_event(previous: _SentState, reading: DownloadsReading) -> HubEvent:
    delta = compute_delta(previous.rows, reading.rows, reading.removed_row_states)
    return HubEvent(
        type=DOWNLOADS_CHANGED,
        data={
            "version": reading.version,
            "upserts": delta.upserts,
            "removed": delta.removed,
            "bulks": list(reading.bulks.values()),
            "summary": reading.summary,
            "paused_by_you": reading.paused_by_you,
        },
    )


def _live_bulks_of(reading: DownloadsReading) -> dict[str, dict[str, object]]:
    return {
        bulk_id: body for bulk_id, body in reading.bulks.items() if bulk_id in reading.live_bulk_ids
    }


def _content_changed(previous: _SentState, reading: DownloadsReading) -> bool:
    delta = compute_delta(previous.rows, reading.rows, reading.removed_row_states)
    return bool(
        delta.upserts
        or delta.removed
        or reading.summary != previous.summary
        or _live_bulks_of(reading) != previous.live_bulks
        or reading.paused_by_you != previous.paused_by_you
    )


def _snapshot_event(reading: DownloadsReading) -> HubEvent:
    return HubEvent(
        type=DOWNLOADS_SNAPSHOT,
        data={
            "version": reading.version,
            "rows": list(reading.rows.values()),
            "summary": reading.summary,
            "bulks": list(reading.bulks.values()),
            "paused_by_you": reading.paused_by_you,
        },
    )


def _deliver_to(subscriber: Subscriber, event: HubEvent) -> None:
    try:
        subscriber.deliver(event)
    except Exception as exc:
        logger.warning("Un suscriptor falló al recibir un evento (%s)", type(exc).__name__)


def _log_unexpected_death(task: "asyncio.Task[None]") -> None:
    """La tarea de un hub sólo debe acabar cancelada. Consume la excepción (así
    nadie la recibe como «never retrieved») y registra sólo el tipo."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("La tarea de un hub murió inesperadamente (%s)", type(exc).__name__)


class UserHub:
    def __init__(
        self,
        user_id: uuid.UUID,
        reader: DownloadsReader,
        *,
        read_slots: asyncio.Semaphore | None = None,
        clock: Clock = time.monotonic,
        sleep: Sleep = asyncio.sleep,
        jitter: Jitter = random.random,
        min_interval_seconds: float = MIN_INTERVAL_SECONDS,
    ) -> None:
        self.user_id = user_id
        self._reader = reader
        self._read_slots = read_slots or asyncio.Semaphore(MAX_CONCURRENT_HUB_READS)
        self._clock = clock
        self._sleep = sleep
        self._jitter = jitter
        self._min_interval_seconds = min_interval_seconds
        self._subscribers: list[Subscriber] = []
        self._joining = 0
        self._sent: _SentState | None = None
        self._live_jobs: dict[uuid.UUID, _LiveJob] = {}
        self._dirty = asyncio.Event()
        self._reading_lock = asyncio.Lock()
        self._last_read_at: float | None = None
        self._task = asyncio.create_task(self._run(), name="realtime-user-hub")
        self._task.add_done_callback(_log_unexpected_death)

    @property
    def last_sent_version(self) -> int | None:
        return None if self._sent is None else self._sent.version

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    @property
    def is_idle(self) -> bool:
        """Sin suscriptores ni suscripciones en curso."""
        return not self._subscribers and self._joining == 0

    async def subscribe(self, subscriber: Subscriber) -> None:
        """Alta atómica bajo el lock de lectura (R11-M2): relee, manda el
        `downloads.changed` a los suscriptores que ya estaban (delta respecto a
        lo último enviado), añade al nuevo, le manda su `downloads.snapshot` y
        fija la base. Si la lectura falla, el suscriptor no se añade."""
        self._joining += 1
        try:
            await self._read_and_announce(subscriber, joining=True)
        finally:
            self._joining -= 1

    async def resend_snapshot(self, subscriber: Subscriber) -> None:
        """Una foto nueva para un suscriptor que ya está dado de alta y perdió
        eventos (su cola desbordó, S9a). Misma lectura atómica que `subscribe`,
        sin volver a añadirlo."""
        await self._read_and_announce(subscriber, joining=False)

    async def _read_and_announce(self, subscriber: Subscriber, *, joining: bool) -> None:
        async with self._reading_lock:
            previous = self._sent
            reading = await self._read()
            # Mismo criterio que `refresh`: un aviso del planificador (pausa,
            # freno) cambia el contenido sin subir la versión, y como aquí se
            # recuerda la lectura, `refresh` ya no lo vería como cambio.
            if previous is not None and (
                reading.version > previous.version
                or (reading.version == previous.version and _content_changed(previous, reading))
            ):
                self._deliver(_changed_event(previous, reading))
            if joining:
                self._subscribers.append(subscriber)
            _deliver_to(subscriber, _snapshot_event(reading))
            if previous is None or reading.version >= previous.version:
                self._remember(reading)

    def remove_subscriber(self, subscriber: Subscriber) -> bool:
        """Idempotente (R11-B5): devuelve si estaba."""
        try:
            self._subscribers.remove(subscriber)
        except ValueError:
            return False
        return True

    def has_subscriber(self, subscriber: Subscriber) -> bool:
        return subscriber in self._subscribers

    def mark_dirty(self) -> None:
        self._dirty.set()

    def needs_reread(self, stored_version: int | None) -> bool:
        """Si la versión de la base supera la última enviada (o aún no hay foto)."""
        if self._sent is None:
            return True
        return stored_version is not None and stored_version > self._sent.version

    async def refresh(self) -> HubEvent | None:
        """Relee y devuelve el `downloads.changed` correspondiente, o `None` si
        la versión no supera la última enviada (o aún no había foto)."""
        async with self._reading_lock:
            previous = self._sent
            reading = await self._read()
            if previous is None:
                self._remember(reading)
                return None
            if reading.version < previous.version:
                return None
            # Una pausa o un freno del planificador no suben la versión pero sí
            # cambian el `queue_wait` de las filas (M24c §2.5): con la misma
            # versión sólo se envía si el contenido cambió.
            if reading.version == previous.version and not _content_changed(previous, reading):
                return None
            event = _changed_event(previous, reading)
            self._remember(reading)
            return event

    def deliver_progress(self, notice: ProgressNotice) -> None:
        """`download.progress` a los suscriptores si el aviso es de un job
        `downloading` de este usuario. Lleva sólo campos reserializados desde la
        proyección SA-1 (intento igual al abierto en la base, nunca por debajo
        de lo conocido), nunca el payload."""
        job = self._live_jobs.get(notice.job_id)
        if job is None or not self._subscribers:
            return
        # Defensa en profundidad (D-233): hoy una fila «Paused by you» se proyecta
        # `queued` y `_live_job_of` ya la descarta, pero si algún día entrara aquí
        # el progreso (y la velocidad/ETA) del job real, que es de otros, le
        # llegaría a quien lo tiene en pausa. Mejor no emitir nada.
        if job.is_paused_by_you:
            return
        if job.progress_seq is not None and notice.seq <= job.progress_seq:
            return
        projected = project_job_progress(
            state=JobState.DOWNLOADING,
            bytes_done=job.bytes_done,
            bytes_total=job.bytes_total,
            phase=job.phase,
            current_attempt=job.attempt,
            notice=notice,
        )
        if projected.progress_seq is None:
            return
        job.bytes_done = projected.bytes_done
        job.bytes_total = projected.bytes_total
        job.phase = None if projected.phase is None else JobPhase(projected.phase)
        job.progress_seq = projected.progress_seq
        self._deliver(
            HubEvent(
                type=DOWNLOAD_PROGRESS,
                data={
                    "job_id": str(notice.job_id),
                    "track_id": job.track_id,
                    "external_video_id": job.external_video_id,
                    "variant_key": job.variant_key,
                    "attempt": projected.attempt,
                    "progress_seq": projected.progress_seq,
                    "phase": projected.phase,
                    "bytes_done": projected.bytes_done,
                    "bytes_total": projected.bytes_total,
                    "percent": projected.percent,
                    "speed_bps": projected.speed_bps,
                    "eta_s": projected.eta_s,
                },
            )
        )

    def deliver_event(self, event: HubEvent) -> None:
        """Entrega un evento que no depende de la foto de descargas a los suscriptores."""
        self._deliver(event)

    def cancel(self) -> "asyncio.Task[None]":
        """Pide parar la tarea y la devuelve para que quien cierre pueda esperarla."""
        self._task.cancel()
        return self._task

    async def _read(self) -> DownloadsReading:
        previous = self._sent
        async with self._read_slots:
            return await self._reader.read_user(
                self.user_id,
                previous_rows={} if previous is None else previous.rows,
                previous_bulk_ids=frozenset() if previous is None else previous.live_bulk_ids,
            )

    def _remember(self, reading: DownloadsReading) -> None:
        self._sent = _SentState(
            version=reading.version,
            rows=reading.rows,
            live_bulk_ids=reading.live_bulk_ids,
            summary=reading.summary,
            live_bulks=_live_bulks_of(reading),
            paused_by_you=reading.paused_by_you,
        )
        live_jobs = {}
        for body in reading.rows.values():
            found = _live_job_of(
                body, reading.open_attempts, is_paused_by_you=reading.paused_by_you
            )
            if found is not None:
                live_jobs[found[0]] = found[1]
        self._live_jobs = live_jobs

    async def _run(self) -> None:
        failures = 0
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
                failures += 1
                logger.warning("Relectura del hub fallida (%s)", type(exc).__name__)
                self._dirty.set()
                await self._sleep(retry_delay(failures, self._jitter))
                continue
            failures = 0
            if event is not None:
                self._deliver(event)

    def _deliver(self, event: HubEvent) -> None:
        for subscriber in tuple(self._subscribers):
            _deliver_to(subscriber, event)


@dataclass(slots=True)
class HubRegistry:
    reader: DownloadsReader
    clock: Clock = time.monotonic
    sleep: Sleep = asyncio.sleep
    jitter: Jitter = random.random
    min_interval_seconds: float = MIN_INTERVAL_SECONDS
    _hubs: dict[uuid.UUID, UserHub] = field(default_factory=dict)
    _closing: set["asyncio.Task[None]"] = field(default_factory=set)
    _read_slots: asyncio.Semaphore = field(
        default_factory=lambda: asyncio.Semaphore(MAX_CONCURRENT_HUB_READS)
    )
    _notice_pending: bool = False
    _last_check_at: float | None = None
    _checker: "asyncio.Task[None] | None" = None
    _scheduler_pending: bool = False
    _last_scheduler_mark_at: float | None = None
    _scheduler_coalescer: "asyncio.Task[None] | None" = None
    #: Avisos `melora_scheduler` recibidos desde que arrancó la API (observable en pruebas).
    scheduler_notices: int = 0
    #: Quién espera qué carátula; sin él `artwork.changed` no se entrega a nadie.
    interest: ArtworkInterest | None = None
    #: Sesiones de admin que esperan eventos de la cola de descargas (M24c-1b).
    admin_queue_interest: AdminQueueInterest | None = None
    #: Sesiones de admin que esperan eventos de una cuenta concreta de la cola (M24c-4 S5b).
    admin_account_interest: AdminAccountInterest | None = None
    #: Lector de la cola de admin. Sin él (o sin interés) no hay hub de admin.
    admin_queue_read: "Callable[[], Awaitable[AdminQueueSnapshot]] | None" = None
    #: Uno por proceso; se crea en el primer disparador, ya dentro del bucle de eventos.
    _admin_hub: "AdminQueueHub | None" = None
    _admin_hub_closed: bool = False
    #: Lector del cuerpo del evento de una cuenta (carátulas sin firmar). Sin él no hay hub de cuentas.
    admin_account_read: "AccountBodyReader | None" = None
    _admin_account_hub: "AdminAccountHub | None" = None
    #: Streams abiertos por sesión, para entregar `artwork.changed` sólo a la sesión interesada.
    _streams_by_session: dict[uuid.UUID, list[Subscriber]] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self._hubs)

    def hub_of(self, user_id: uuid.UUID) -> UserHub | None:
        return self._hubs.get(user_id)

    async def subscribe(
        self,
        user_id: uuid.UUID,
        subscriber: Subscriber,
        session_id: uuid.UUID | None = None,
    ) -> UserHub:
        """Da de alta un stream y le entrega su `downloads.snapshot` (ver
        `UserHub.subscribe`). Si la lectura falla, la excepción sale y no queda
        ni suscriptor ni hub.

        **Condición para S9 (SA-cond): `user_id` debe salir únicamente del
        principal autenticado** (la sesión que validó la dependencia de auth),
        nunca de un parámetro, cabecera o cuerpo de la petición: el hub entrega
        las descargas de ese usuario sin volver a comprobar quién pregunta."""
        hub = self._hubs.get(user_id)
        if hub is None:
            hub = UserHub(
                user_id,
                self.reader,
                read_slots=self._read_slots,
                clock=self.clock,
                sleep=self.sleep,
                jitter=self.jitter,
                min_interval_seconds=self.min_interval_seconds,
            )
            self._hubs[user_id] = hub
        try:
            await hub.subscribe(subscriber)
        except BaseException:
            self._close_if_idle(user_id, hub)
            raise
        if session_id is not None:
            self._streams_by_session.setdefault(session_id, []).append(subscriber)
        return hub

    async def resend_snapshot(self, user_id: uuid.UUID, subscriber: Subscriber) -> bool:
        """Nueva `downloads.snapshot` para un stream ya suscrito. Devuelve
        `False` si su hub ya no existe (el servidor se apaga): el stream no tiene
        a quién pedirle la foto y debe terminar, no reintentar (R12-M2)."""
        hub = self._hubs.get(user_id)
        if hub is None:
            return False
        await hub.resend_snapshot(subscriber)
        return True

    def unsubscribe(self, user_id: uuid.UUID, subscriber: Subscriber) -> None:
        """Al irse el último suscriptor se descartan el hub y su último estado.
        Idempotente: darse de baja dos veces no hace nada la segunda."""
        self._forget_stream(subscriber)
        hub = self._hubs.get(user_id)
        if hub is None or not hub.remove_subscriber(subscriber):
            return
        self._close_if_idle(user_id, hub)

    def notify_downloads_changed(self) -> None:
        """Aviso `melora_downloads` o reconexión de la escucha (se pudieron perder avisos, también
        los de admin). Síncrono (lo llama el listener): sólo anota y despierta la tarea que agrupa."""
        # Antes del `return`: el hub de admin no depende de que haya hubs de usuario.
        self._mark_admin_queue_dirty()
        self.mark_admin_account_dirty()
        if not self._hubs:
            return
        self._notice_pending = True
        if self._checker is None:
            self._checker = asyncio.create_task(self._run_checker(), name="realtime-hub-checker")

    def notify_scheduler_changed(self) -> None:
        """Aviso `melora_scheduler` (pausa, paralelismo o freno cambiaron). Síncrono.

        Cuenta el aviso (para las pruebas) y marca sucio el hub de admin en el acto (tiene su propia
        ventana). Los hubs de usuario también dependen de la pausa y del freno (`queue_wait`, spec
        m24c 1.2 y 2.5), pero cada marcado son N relecturas: se agrupan en `_run_scheduler_coalescer`."""
        self.scheduler_notices += 1
        self.mark_scheduler_state_dirty()

    def mark_scheduler_state_dirty(self) -> None:
        """Marca el hub de admin y, agrupados, los de usuario, sin contar un aviso. Lo usa también la
        reconexión de la escucha: se pudieron perder avisos `melora_scheduler`, pero no se recibió
        ninguno, y `scheduler_notices` cuenta los recibidos."""
        self._mark_admin_queue_dirty()
        self.mark_admin_account_dirty()
        if not self._hubs:
            return
        self._scheduler_pending = True
        if self._scheduler_coalescer is None:
            self._scheduler_coalescer = asyncio.create_task(
                self._run_scheduler_coalescer(), name="realtime-hub-scheduler-coalescer"
            )

    def notify_progress(self, notice: ProgressNotice) -> None:
        """Aviso `melora_progress` ya validado por el listener."""
        for hub in tuple(self._hubs.values()):
            hub.deliver_progress(notice)
        if self._admin_account_hub is not None:
            self._admin_account_hub.notify_progress(notice)

    def notify_artwork_changes(self, changes: Sequence[ArtworkChange]) -> None:
        """Lote de carátulas releídas (S11a). Síncrono: lo llama el listener.

        Cada sesión recibe **sólo** los ids que anotó (el pedido o su superviviente), con el id
        anotado como `artwork_id` —es el que el cliente tiene— y el estado de la superviviente.
        Los elementos van sin URL: cada stream firma los suyos con su usuario y su sesión
        (`routes/events.py`). Un estado definitivo borra la anotación. Una sesión sin stream
        abierto conserva la suya hasta que caduque: el aviso se pierde, la renovación lo cubre.
        """
        interest = self.interest
        if interest is None or not changes or not self._streams_by_session:
            return
        ids = {i for change in changes for i in (change.requested_id, change.artwork_id)}
        for session_id, matched in interest.sessions_matching(ids).items():
            streams = self._streams_by_session.get(session_id)
            if not streams:
                continue
            items: dict[uuid.UUID, dict[str, object]] = {}
            for change in changes:
                for artwork_id in {change.requested_id, change.artwork_id} & matched:
                    items[artwork_id] = {
                        "artwork_id": str(artwork_id),
                        "state": change.state,
                        "blurhash": change.blurhash,
                        "url": None,
                        "expires_at": None,
                    }
            interest.forget(
                session_id,
                [
                    artwork_id
                    for artwork_id, item in items.items()
                    if item["state"] in _FINAL_ARTWORK_STATES
                ],
            )
            elements = list(items.values())
            for start in range(0, len(elements), ARTWORK_ITEMS_PER_EVENT):
                event = HubEvent(
                    type=ARTWORK_CHANGED,
                    data={"items": elements[start : start + ARTWORK_ITEMS_PER_EVENT]},
                )
                for stream in tuple(streams):
                    _deliver_to(stream, event)

    def notify_import_changes(self, changes: Sequence[ImportChange]) -> None:
        """Importaciones releídas por el listener. Cada una va **sólo** a los streams de su
        dueño (`user_id` sale de la fila releída, no del aviso); sin streams abiertos se
        descarta: el cliente relee las activas al reconectar."""
        for change in changes:
            hub = self._hubs.get(change.user_id)
            if hub is None:
                continue
            hub.deliver_event(
                HubEvent(
                    type=PLAYLIST_IMPORT_CHANGED,
                    data={
                        "import_id": str(change.import_id),
                        "playlist_id": None if change.playlist_id is None else str(change.playlist_id),
                        "state": change.state,
                    },
                )
            )

    def notify_account_link_changes(self, changes: Sequence[AccountLinkChange]) -> None:
        """Sólo a los streams del dueño; sin streams abiertos se descarta (el cliente relee)."""
        for change in changes:
            hub = self._hubs.get(change.user_id)
            if hub is None:
                continue
            hub.deliver_event(
                HubEvent(
                    type=ACCOUNT_LINK_CHANGED,
                    data={"provider": ACCOUNT_LINK_PROVIDER_LASTFM, "state": change.state},
                )
            )

    def notify_account_event(self, event: AccountEvent) -> None:
        """Un cambio de cuenta a todos los streams del usuario (otros dispositivos incluidos).
        Sin streams en este proceso, no hace nada. El nombre del evento es el del aviso; los datos
        se reconstruyen campo a campo, sin el `user_id`.

        El interés de admin se borra **antes** de mirar si hay hub: un admin puede tener interés
        anotado sin un stream abierto en este proceso (§1.6)."""
        if self.admin_queue_interest is not None and event.type in (
            EVENT_PERMISSIONS_CHANGED,
            EVENT_STATUS_CHANGED,
        ):
            self.admin_queue_interest.forget_user(event.user_id)
        if (
            self.admin_queue_interest is not None
            and event.type == EVENT_SESSION_REVOKED
            and event.session_id is not None
        ):
            self.admin_queue_interest.forget_session(event.session_id)
        if self.admin_account_interest is not None and event.type in (
            EVENT_PERMISSIONS_CHANGED,
            EVENT_STATUS_CHANGED,
        ):
            self.admin_account_interest.forget_user(event.user_id)
        if (
            self.admin_account_interest is not None
            and event.type == EVENT_SESSION_REVOKED
            and event.session_id is not None
        ):
            self.admin_account_interest.forget_session(event.session_id)
        hub = self._hubs.get(event.user_id)
        if hub is None:
            return
        data: dict[str, object]
        if event.type == EVENT_PERMISSIONS_CHANGED:
            data = {"permissions_version": event.permissions_version}
        elif event.type == EVENT_STATUS_CHANGED:
            data = {"status": "disabled"}
        else:
            data = {"session_id": str(event.session_id), "reason_code": event.reason_code}
        hub.deliver_event(HubEvent(type=event.type, data=data))

    def notify_personalization_changes(self, changes: Sequence[PersonalizationChange]) -> None:
        """Sólo a los streams del dueño; sin streams abiertos se descarta (el cliente relee)."""
        for change in changes:
            hub = self._hubs.get(change.user_id)
            if hub is None:
                continue
            hub.deliver_event(
                HubEvent(
                    type=PERSONALIZATION_STATUS_CHANGED,
                    data={"state": change.state, "reason_code": change.reason_code},
                )
            )

    def notify_mix_invalidations(self, changes: Sequence[MixInvalidation]) -> None:
        """Sólo a los streams del dueño y sólo ids: el cliente relee. Sin streams, se descarta."""
        for change in changes:
            hub = self._hubs.get(change.user_id)
            if hub is None:
                continue
            hub.deliver_event(
                HubEvent(
                    type=PERSONALIZATION_INVALIDATED,
                    data={"scope": change.scope, "mix_ids": [str(mix_id) for mix_id in change.mix_ids]},
                )
            )

    def notify_all_personalization_invalidated(self) -> None:
        """Tras una caída de la escucha pudieron perderse avisos de mixes: todos los conectados releen."""
        for hub in tuple(self._hubs.values()):
            hub.deliver_event(
                HubEvent(type=PERSONALIZATION_INVALIDATED, data={"scope": SCOPE_ALL, "mix_ids": []})
            )

    def notify_all_lastfm_reread(self) -> None:
        """Tras una caída de la escucha pudieron perderse avisos de vínculo y de scrobbling:
        todos los conectados releen. `state: null` es «relee» (DM-24); sin datos de usuario."""
        for hub in tuple(self._hubs.values()):
            hub.deliver_event(
                HubEvent(
                    type=ACCOUNT_LINK_CHANGED,
                    data={"provider": ACCOUNT_LINK_PROVIDER_LASTFM, "state": None},
                )
            )
            hub.deliver_event(HubEvent(type=LASTFM_SCROBBLING_CHANGED, data={}))

    def notify_scrobbling_changes(self, user_ids: Sequence[uuid.UUID]) -> None:
        """Sólo a los streams del dueño y sin datos: el cliente relee. Sin streams, se descarta."""
        for user_id in user_ids:
            hub = self._hubs.get(user_id)
            if hub is None:
                continue
            hub.deliver_event(HubEvent(type=LASTFM_SCROBBLING_CHANGED, data={}))

    def notify_loved_sync_changes(self, changes: Sequence[LovedSyncChange]) -> None:
        """Sólo a los streams del dueño; sin streams abiertos se descarta (el cliente relee)."""
        for change in changes:
            hub = self._hubs.get(change.user_id)
            if hub is None:
                continue
            hub.deliver_event(HubEvent(type=LASTFM_LOVED_SYNC_CHANGED, data={"state": change.state}))

    def _mark_admin_queue_dirty(self) -> None:
        if self._admin_hub_closed or self.admin_queue_read is None or self.admin_queue_interest is None:
            return
        if self._admin_hub is None:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return  # el hub crea su tarea en el constructor: sin bucle no se puede
            # Import diferido: admin_queue_hub importa de este módulo.
            from melora.realtime.admin_queue_hub import AdminQueueHub

            self._admin_hub = AdminQueueHub(
                self.admin_queue_read,
                self.admin_queue_interest,
                self._deliver_admin_event,
                clock=self.clock,
                sleep=self.sleep,
                jitter=self.jitter,
            )
        self._admin_hub.mark_dirty()

    def mark_admin_account_dirty(self) -> None:
        """Marca el hub de cuentas de admin (creación perezosa). También lo llama la ruta tras anotar
        un interés, para que la sesión recién anotada reciba su primera foto sin esperar otro cambio."""
        if self._admin_hub_closed or self.admin_account_read is None or self.admin_account_interest is None:
            return
        if self._admin_account_hub is None:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return  # el hub crea su tarea en el constructor: sin bucle no se puede
            # Import diferido: admin_account_hub importa de este módulo.
            from melora.realtime.admin_account_hub import AdminAccountHub

            self._admin_account_hub = AdminAccountHub(
                self.admin_account_read,
                self.admin_account_interest,
                self._deliver_admin_event,
                clock=self.clock,
                sleep=self.sleep,
                jitter=self.jitter,
            )
        self._admin_account_hub.mark_dirty()

    def _deliver_admin_event(self,session_id: uuid.UUID, user_id: uuid.UUID, event: HubEvent) -> None:
        """Solo a los streams de esa sesión que además pertenecen a `user_id`: una anotación de
        interés no autoriza a entregar a un stream de otro usuario."""
        hub = self._hubs.get(user_id)
        if hub is None:
            return
        for subscriber in tuple(self._streams_by_session.get(session_id, ())):
            if hub.has_subscriber(subscriber):
                _deliver_to(subscriber, event)

    def _forget_stream(self, subscriber: Subscriber) -> None:
        for session_id, streams in tuple(self._streams_by_session.items()):
            if subscriber in streams:
                streams.remove(subscriber)
            if not streams:
                del self._streams_by_session[session_id]

    async def check_versions(self) -> bool:
        """Una consulta para todos los hubs conectados; marca sucio los que
        tienen una versión mayor que la última enviada. Devuelve `False` si la
        consulta falló."""
        user_ids = list(self._hubs)
        if not user_ids:
            return True
        try:
            versions = await self.reader.read_versions(user_ids)
        except Exception as exc:
            logger.warning(
                "No se pudieron leer las versiones de descargas (%s)", type(exc).__name__
            )
            return False
        for user_id in user_ids:
            hub = self._hubs.get(user_id)
            if hub is not None and hub.needs_reread(versions.get(user_id)):
                hub.mark_dirty()
        return True

    async def shutdown(self) -> None:
        checker = self._checker
        if checker is not None:
            checker.cancel()
        coalescer = self._scheduler_coalescer
        if coalescer is not None:
            coalescer.cancel()
        self._admin_hub_closed = True
        admin_task = None if self._admin_hub is None else self._admin_hub.cancel()
        self._admin_hub = None
        account_task = None if self._admin_account_hub is None else self._admin_account_hub.cancel()
        self._admin_account_hub = None
        for hub in self._hubs.values():
            self._closing.add(self._cancel_tracked(hub))
        self._hubs.clear()
        self._streams_by_session.clear()
        if self.admin_account_interest is not None:
            self.admin_account_interest.clear()
        pending = [task for task in (*self._closing, checker, coalescer, admin_task, account_task) if task is not None]
        for task in pending:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                # La tarea de un hub que murió ya registró su tipo al morir.
                pass

    def _close_if_idle(self, user_id: uuid.UUID, hub: UserHub) -> None:
        if not hub.is_idle or self._hubs.get(user_id) is not hub:
            return
        del self._hubs[user_id]
        self._closing.add(self._cancel_tracked(hub))

    def _cancel_tracked(self, hub: UserHub) -> "asyncio.Task[None]":
        """Cancela y deja que la tarea salga sola de `_closing` al terminar: si
        no, retendría el hub y su última foto para siempre (R11-A1)."""
        task = hub.cancel()
        task.add_done_callback(self._closing.discard)
        return task

    async def _run_scheduler_coalescer(self) -> None:
        try:
            while self._scheduler_pending:
                if self._last_scheduler_mark_at is not None:
                    remaining = (
                        self._last_scheduler_mark_at + SCHEDULER_COALESCE_SECONDS - self.clock()
                    )
                    if remaining > 0:
                        await self.sleep(remaining)
                self._scheduler_pending = False
                self._last_scheduler_mark_at = self.clock()
                for hub in tuple(self._hubs.values()):
                    hub.mark_dirty()
        finally:
            self._scheduler_coalescer = None

    async def _run_checker(self) -> None:
        failures = 0
        try:
            while self._notice_pending:
                if self._last_check_at is not None:
                    remaining = self._last_check_at + self.min_interval_seconds - self.clock()
                    if remaining > 0:
                        await self.sleep(remaining)
                self._notice_pending = False
                self._last_check_at = self.clock()
                if await self.check_versions():
                    failures = 0
                    continue
                failures += 1
                self._notice_pending = True
                await self.sleep(retry_delay(failures, self.jitter))
        finally:
            self._checker = None
