"""El runner en segundo plano de la importación de playlists (M20 S5a, spec §2.4-§2.5 y [DM-3]).

Un turno: (1) en el primer turno con la clave 12, marca `failed/interrupted` las `reading` de
un arranque anterior; (2) lee las `reading` nuevas (`PlaylistImportService.run_reading`);
(3) resuelve expedientes `queued` (y `transient_failure` pasados 10 min) con reparto por turnos
entre usuarios a ~1 expediente/s global [DM-10]; (4) cierra las importaciones sin pendientes,
caduca los fallos transitorios viejos y purga a los 30 días [DM-11].

Mismo patrón que `acquisition/bulk_drainer.py`: la clave 12 de **sesión** se sostiene todo el
turno en una conexión dedicada que sólo lee; cada escritura va en su propia transacción corta
(la hace `ResolutionService.resolve_queued` o este módulo). Un fallo de un expediente se
registra y el turno sigue.

Ventana de la interrupción: sin estado "reclamada", "de un arranque anterior" sólo se distingue
por tiempo. Se interrumpen las `reading` creadas antes de la hora de base de datos del primer
turno que obtiene la clave; una creada entre el arranque del proceso y ese turno sobrevive.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit.search_result_audit import (
    SEARCH_RESULT_CAP_WINDOW,
    count_search_result_downloads,
    next_search_result_slot_at,
)
from melora.data.advisory_lock import try_hold_playlist_import_runner_lock
from melora.library import playlist_import_store as store
from melora.library.playlist_import_service import PlaylistImportService
from melora.matching.models import ResolutionState
from melora.matching.service import ResolutionService
from melora.media.artwork_store import ArtworkStore

logger = logging.getLogger(__name__)

#: Holgura sobre el plazo de lectura antes de dar por muerta una `reading` ajena.
STALE_READING_MARGIN = timedelta(seconds=60)

_DATABASE_NOW_SQL = text("SELECT now()")


@dataclass(frozen=True, slots=True)
class PlaylistImportRunnerSettings:
    interval_seconds: float = 5
    #: Expedientes por usuario y por turno, y tope de expedientes del turno entero.
    batch: int = 10
    #: [DM-10] ~1 búsqueda/s global.
    resolve_min_interval_seconds: float = 1
    resolve_timeout_seconds: float = 60
    #: Plazo total de la lectura de una playlist; vencido => `failed/upstream_timeout`.
    read_timeout_seconds: float = 300
    transient_retry_after_minutes: int = 10
    #: Pasado esto un fallo transitorio deja de reintentarse y caduca.
    transient_give_up_hours: int = 6
    #: [DM-11]
    purge_after_days: int = 30
    enabled: bool = True


@dataclass(slots=True)
class RunnerTurnResult:
    lock_skipped: bool = False
    interrupted: int = 0
    read: int = 0
    resolved: int = 0
    reused: int = 0
    needs_choice: int = 0
    not_found: int = 0
    transient: int = 0
    #: Fallos de base de datos, de proveedor o plazos agotados; se reintentan en otro turno.
    errors: int = 0
    paused_users: int = 0
    provider_halted: bool = False
    finished: int = 0
    expired: int = 0
    purged: int = 0


async def run_forever(
    runner: "PlaylistImportRunner",
    settings: PlaylistImportRunnerSettings,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Un turno tras otro hasta que lo cancelen. Un turno que falla se registra y el bucle
    sigue; `CancelledError` hereda de `BaseException` y el apagado funciona.
    """
    while True:
        try:
            await runner.run_turn()
        except Exception:
            logger.exception("Falló un turno del runner de importaciones.")
        await sleep(settings.interval_seconds)


class PlaylistImportRunner:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        imports: PlaylistImportService,
        resolution: ResolutionService,
        settings: PlaylistImportRunnerSettings,
        clock: Callable[[], datetime],
        search_result_daily_cap: int,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        artwork_store: ArtworkStore | None = None,
    ) -> None:
        self._engine = engine
        self._imports = imports
        self._resolution = resolution
        self._settings = settings
        self._clock = clock
        self._search_result_daily_cap = search_result_daily_cap
        self._sleep = sleep
        self._artwork_store = artwork_store
        self._has_interrupted_stale_readings = False
        self._last_resolve_at: datetime | None = None
        self._last_served_user_id: uuid.UUID | None = None
        #: Hasta cuándo se salta a un usuario que agotó su tope diario. En memoria: se deriva
        #: de la auditoría en cada turno, no hace falta persistirlo.
        self._paused_until: dict[uuid.UUID, datetime] = {}

    def paused_until(self, user_id: uuid.UUID) -> datetime | None:
        until = self._paused_until.get(user_id)
        return until if until is not None and until > self._clock() else None

    async def run_turn(self) -> RunnerTurnResult:
        result = RunnerTurnResult()
        async with try_hold_playlist_import_runner_lock(self._engine) as lock_connection:
            if lock_connection is None:
                result.lock_skipped = True
                return result
            database_now = await lock_connection.scalar(_DATABASE_NOW_SQL)
            await self._interrupt_stale_readings_once(database_now, result)
            await self._read_pending(lock_connection, result)
            try:
                await self._resolve_round(lock_connection, database_now, result)
            finally:
                await self._close_and_purge(database_now, result)
        return result

    async def _interrupt_stale_readings_once(
        self, database_now: datetime, result: RunnerTurnResult
    ) -> None:
        # Un turno sin la clave no llega aquí, así que no gasta la marca.
        if self._has_interrupted_stale_readings:
            return
        # Una `reading` más reciente que su plazo puede estar leyéndola otra réplica.
        cutoff = database_now - timedelta(seconds=self._settings.read_timeout_seconds) - STALE_READING_MARGIN
        async with self._engine.begin() as connection:
            result.interrupted = await store.interrupt_stale_readings(connection, cutoff)
        self._has_interrupted_stale_readings = True

    async def _read_pending(self, lock_connection: AsyncConnection, result: RunnerTurnResult) -> None:
        for import_id in await store.list_reading_import_ids(lock_connection):
            try:
                await self._imports.run_reading(
                    import_id, timeout_seconds=self._settings.read_timeout_seconds
                )
                result.read += 1
            except Exception:
                # `run_reading` ya traduce los fallos del proveedor; esto es la red de
                # seguridad: la importación queda `reading` y la recoge el siguiente arranque.
                logger.exception("Falló la lectura de una importación (id=%s).", import_id)
                result.errors += 1

    async def _resolve_round(
        self, lock_connection: AsyncConnection, database_now: datetime, result: RunnerTurnResult
    ) -> None:
        retry_before = database_now - timedelta(minutes=self._settings.transient_retry_after_minutes)
        due = await store.list_due_resolutions(
            lock_connection, retry_before=retry_before, per_user_limit=self._settings.batch
        )
        queues = await self._queues_of_unpaused_users(lock_connection, due, database_now, result)
        for user_id, resolution_id in self._in_turn_order(queues, self._settings.batch):
            if self.paused_until(user_id) is not None:
                continue
            if not await self._resolve_one(user_id, resolution_id, result):
                break

    async def _queues_of_unpaused_users(
        self,
        lock_connection: AsyncConnection,
        due: list[store.DueResolution],
        database_now: datetime,
        result: RunnerTurnResult,
    ) -> dict[uuid.UUID, deque[uuid.UUID]]:
        queues: dict[uuid.UUID, deque[uuid.UUID]] = {}
        for item in due:
            queues.setdefault(item.user_id, deque()).append(item.resolution_id)
        for user_id in list(queues):
            if self.paused_until(user_id) is not None or await self._is_at_daily_cap(
                lock_connection, user_id, database_now
            ):
                del queues[user_id]
                result.paused_users += 1
        return queues

    async def _is_at_daily_cap(
        self, lock_connection: AsyncConnection, user_id: uuid.UUID, database_now: datetime
    ) -> bool:
        """Tope diario de resultados de búsqueda del dueño (§2.5): agotado => se salta a ese
        usuario hasta que caduque su fila más antigua de la ventana.
        """
        used = await count_search_result_downloads(lock_connection, user_id, database_now)
        if used < self._search_result_daily_cap:
            self._paused_until.pop(user_id, None)
            return False
        slot = await next_search_result_slot_at(lock_connection, user_id, database_now)
        self._paused_until[user_id] = (
            slot if slot is not None else self._clock() + SEARCH_RESULT_CAP_WINDOW
        )
        return True

    def _in_turn_order(
        self, queues: dict[uuid.UUID, deque[uuid.UUID]], budget: int
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """Un expediente por usuario y vuelta (D-56), empezando por el siguiente al último
        servido para que nadie sea siempre el primero.
        """
        users = list(queues)
        if self._last_served_user_id in queues:
            start = users.index(self._last_served_user_id) + 1
            users = users[start:] + users[:start]
        ordered: list[tuple[uuid.UUID, uuid.UUID]] = []
        while len(ordered) < budget and any(queues.values()):
            for user_id in users:
                if queues[user_id] and len(ordered) < budget:
                    ordered.append((user_id, queues[user_id].popleft()))
        return ordered

    async def _resolve_one(
        self, user_id: uuid.UUID, resolution_id: uuid.UUID, result: RunnerTurnResult
    ) -> bool:
        """Devuelve falso si hay que dejar de resolver este turno (el proveedor frenó)."""
        await self._pace()
        self._last_served_user_id = user_id
        try:
            outcome = await asyncio.wait_for(
                self._resolution.resolve_queued(
                    resolution_id,
                    cap=self._search_result_daily_cap,
                    artwork_store=self._artwork_store,
                ),
                timeout=self._settings.resolve_timeout_seconds,
            )
        except Exception as error:
            # Cualquier fallo, no sólo los previstos: si el expediente se quedara el primero de la
            # cola volvería a fallar en cada turno y nada se resolvería nunca.
            logger.exception(
                "Falló la resolución de un expediente de importación (id=%s).", resolution_id
            )
            result.errors += 1
            await self._park(resolution_id, type(error).__name__)
            return True
        finally:
            self._last_resolve_at = self._clock()
        if outcome.daily_cap:
            # Carrera con otro camino que gastó el tope: el pre-chequeo del turno siguiente
            # calculará la hora exacta; mientras tanto se salta al usuario una ventana corta.
            self._paused_until[user_id] = self._clock() + timedelta(minutes=1)
            result.paused_users += 1
            return True
        if outcome.rate_limited:
            result.provider_halted = True
            result.transient += 1
            return False
        self._count(outcome.state, outcome.reused, result)
        return True

    async def _park(self, resolution_id: uuid.UUID, failure_kind: str) -> None:
        try:
            async with self._engine.begin() as connection:
                await store.park_resolution_as_transient(connection, resolution_id, failure_kind)
        except SQLAlchemyError:
            logger.exception("No se pudo apartar el expediente fallido (id=%s).", resolution_id)

    async def _pace(self) -> None:
        if self._last_resolve_at is None:
            return
        elapsed = (self._clock() - self._last_resolve_at).total_seconds()
        wait = self._settings.resolve_min_interval_seconds - elapsed
        if wait > 0:
            await self._sleep(wait)

    @staticmethod
    def _count(state: ResolutionState, reused: bool, result: RunnerTurnResult) -> None:
        if reused:
            result.reused += 1
        elif state is ResolutionState.RESOLVED_AUTO:
            result.resolved += 1
        elif state is ResolutionState.NEEDS_CHOICE:
            result.needs_choice += 1
        elif state is ResolutionState.TRANSIENT_FAILURE:
            result.transient += 1
        elif state is not ResolutionState.QUEUED:
            result.not_found += 1

    async def _close_and_purge(self, database_now: datetime, result: RunnerTurnResult) -> None:
        now = database_now
        give_up_before = now - timedelta(hours=self._settings.transient_give_up_hours)
        purge_before = now - timedelta(days=self._settings.purge_after_days)
        try:
            async with self._engine.begin() as connection:
                result.expired = await store.expire_stale_transient(connection, give_up_before)
                result.finished = await store.finish_idle_imports(connection)
                result.purged = await store.purge_old_imports(connection, purge_before)
        except SQLAlchemyError:
            logger.exception(
                "Falló el cierre o la purga de importaciones; se reintenta en el siguiente turno."
            )
            result.errors += 1
