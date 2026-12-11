"""Runner de la sincronización de loved de Last.fm.

Un turno (`run_turn`) toma la clave 13, lee la hora de la base de datos y corre la fase A (por
usuario) y, si ésta no pide saltarla, la fase B (global). `run_forever` repite turnos.

Logs: nunca el `LovedItem` ni nombres de artista/título; sólo el tipo de la excepción.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.data.advisory_lock import try_hold_loved_sync_runner_lock
from melora.lastfm.gate import LastFmGate
from melora.lastfm.love_reconcile import LoveReconciler
from melora.lastfm.loved_item_store import LovedItem, LovedItemStore
from melora.lastfm.loved_like_writer import RESULTS_THAT_CHANGE_CARD, LikeWriteResult, LovedLikeWriter
from melora.lastfm.loved_outcome import LovedOutcome, LovedOutcomeKind
from melora.lastfm.loved_resolver import LovedResolver
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.live_track import TracksBusyError

logger = logging.getLogger(__name__)

#: Tope de cada espera por espaciado del presupuesto de YTM (`ytm_budget_store.py:23`).
MAX_SPACING_SLEEP_SECONDS = 5

_DATABASE_NOW_SQL = text("SELECT now()")

#: «Base caída». Los stores y el escritor no traducen los errores del driver a `DatabaseUnavailableError`,
#: así que se tratan también las excepciones crudas de conexión (mismo criterio que la ruta de likes).
_DATABASE_DOWN = (DatabaseUnavailableError, OperationalError, InterfaceError, OSError)


@dataclass(frozen=True, slots=True)
class LovedSyncRunnerSettings:
    interval_seconds: float = 30
    #: Ítems resueltos por turno en la fase B.
    resolutions_per_turn: int = 20
    resolve_timeout_seconds: float = 60
    #: Tope de tiempo de la fase B: al superarlo no se empieza otro ítem.
    resolution_step_budget_seconds: float = 120
    spacing_retry_max: int = 1
    enabled: bool = True


@dataclass(slots=True)
class LovedTurnResult:
    lock_skipped: bool = False
    users: int = 0
    seeded: int = 0
    marked_removed: int = 0
    unmarked_removed: int = 0
    picks_settled: int = 0
    picks_closed: int = 0
    likes_imported: int = 0
    likes_already: int = 0
    likes_not_applicable: int = 0
    likes_signal_gone: int = 0
    removed: int = 0
    retried_failed: int = 0
    initial_completed: int = 0
    resolved: int = 0
    needs_pick: int = 0
    no_match: int = 0
    transient: int = 0
    no_budget: int = 0
    spacing: int = 0
    waits: int = 0
    provider_halted: bool = False
    step_budget_exhausted: bool = False
    errors: int = 0
    notifications: int = 0


async def run_forever(
    runner: "LovedSyncRunner",
    settings: LovedSyncRunnerSettings,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Un turno tras otro hasta que lo cancelen. Un turno que falla se registra (sólo el tipo
    de la excepción) y el bucle sigue; `CancelledError` hereda de `BaseException` y sale.
    """
    while True:
        try:
            await runner.run_turn()
        except Exception as error:
            logger.warning("Falló un turno del runner de loved: %s", type(error).__name__)
        await sleep(settings.interval_seconds)


@dataclass(slots=True)
class _UserProgress:
    """Si algún paso del usuario ya cambió la tarjeta; sobrevive a un fallo posterior."""

    changed: bool = False


class LovedSyncRunner:
    def __init__(
        self,
        *,
        engine: AsyncEngine | None = None,
        item_store: LovedItemStore,
        like_writer: LovedLikeWriter,
        notify: Callable[[uuid.UUID], Awaitable[None]],
        settings: LovedSyncRunnerSettings,
        resolver: LovedResolver | None = None,
        db_now: Callable[[], Awaitable[datetime]] | None = None,
        jitter: Callable[[], float] = random.random,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        gate: LastFmGate | None = None,
        love_reconciler: LoveReconciler | None = None,
    ) -> None:
        self._gate = gate
        self._love_reconciler = love_reconciler
        self._engine = engine
        self._item_store = item_store
        self._like_writer = like_writer
        self._notify = notify
        self._settings = settings
        self._resolver = resolver
        self._db_now = db_now
        self._jitter = jitter
        self._sleep = sleep
        self._monotonic = monotonic

    async def run_turn(self) -> LovedTurnResult:
        """Un turno con la clave 13: hora de base de datos, fase A y, si procede, fase B."""
        if self._engine is None:
            raise RuntimeError("run_turn necesita el engine.")
        result = LovedTurnResult()
        async with try_hold_loved_sync_runner_lock(self._engine) as lock_connection:
            if lock_connection is None:
                result.lock_skipped = True
                return result
            await self._reconcile_likes_if_requested()
            seeded_before = await lock_connection.scalar(_DATABASE_NOW_SQL)

            async def read_database_now() -> datetime:
                # La conexión del lock sólo lee la hora; el resto escribe en sus transacciones.
                return await lock_connection.scalar(_DATABASE_NOW_SQL)

            if await self.run_phase_a(seeded_before, result):
                await self.run_phase_b(result, self._db_now or read_database_now)
        logger.info(
            "Turno de loved: usuarios=%d sembrados=%d resueltos=%d pendientes_de_elegir=%d "
            "sin_coincidencia=%d transitorios=%d errores=%d avisos=%d",
            result.users,
            result.seeded,
            result.resolved,
            result.needs_pick,
            result.no_match,
            result.transient,
            result.errors,
            result.notifications,
        )
        return result

    async def _reconcile_likes_if_requested(self) -> None:
        """Pasada de reconciliación de likes si hay marca y las lecturas están permitidas.

        Con el aviso de Pro puesto no se encola nada: quedaría retenido sin aportar. Un fallo no tumba el turno:
        la marca sigue puesta y se reintenta en el turno siguiente.
        """
        if self._gate is None or self._love_reconciler is None:
            return
        try:
            state = await self._gate.state()
            requested_at = state.love_reconcile_requested_at
            if not state.reads_allowed or requested_at is None:
                return
            counts = await self._love_reconciler.reconcile()
            consumed = await self._gate.consume_love_reconcile(requested_at)
        except _DATABASE_DOWN:
            logger.warning("Sin base de datos al reconciliar likes con Last.fm; se reintenta en el turno siguiente.")
            return
        except Exception as error:
            logger.warning("Falló la reconciliación de likes con Last.fm: %s", type(error).__name__)
            return
        logger.info(
            "Reconciliación de likes con Last.fm: usuarios=%d loves=%d unloves=%d marca_consumida=%s",
            counts.users,
            counts.loves,
            counts.unloves,
            consumed,
        )

    async def run_phase_a(self, seeded_before: datetime, result: LovedTurnResult) -> bool:
        """Pasos 1-5 para todos los usuarios; devuelve False si hay que saltarse la fase B."""
        try:
            user_ids = await self._item_store.users_to_sync()
        except _DATABASE_DOWN:
            logger.warning("Sin base de datos al listar usuarios de loved; se salta el turno.")
            return False
        for user_id in user_ids:
            result.users += 1
            progress = _UserProgress()
            try:
                await self._sync_user(user_id, seeded_before, result, progress)
            except TracksBusyError:
                # Un merge atascado en las pistas de **este** usuario no es «base caída»: se cuenta y sigue el resto.
                result.errors += 1
                logger.warning(
                    "Pistas ocupadas o en interbloqueo con un merge en la fase A de loved; "
                    "se sigue con el siguiente usuario."
                )
            except _DATABASE_DOWN:
                result.errors += 1
                logger.warning("Sin base de datos en la fase A de loved; se salta la fase B.")
                return False
            except Exception as error:
                result.errors += 1
                logger.warning("Falló la fase A de loved de un usuario: %s", type(error).__name__)
            # Cada paso es su propia transacción: lo ya escrito está confirmado aunque
            # un paso posterior falle, así que la tarjeta debe avisarse igualmente.
            await self._notify_if_changed(user_id, progress.changed, result)
        return True

    async def _sync_user(
        self, user_id: uuid.UUID, seeded_before: datetime, result: LovedTurnResult, progress: _UserProgress
    ) -> None:
        store = self._item_store

        seeded = await store.seed_user(user_id)
        result.seeded += seeded
        progress.changed |= seeded > 0

        if await store.mark_initial_completed(user_id, seeded_before):
            result.initial_completed += 1
            progress.changed = True

        marked, unmarked = await store.reconcile_removed_locally(user_id)
        result.marked_removed += marked
        result.unmarked_removed += unmarked
        progress.changed |= marked + unmarked > 0

        settled = await store.settle_resolved_picks(user_id)
        result.picks_settled += settled
        progress.changed |= settled > 0

        closed = await store.close_abandoned_picks(user_id)
        result.picks_closed += closed
        progress.changed |= closed > 0

        for artist_key, title_key in await store.resolved_without_like(user_id):
            outcome = await self._like_writer.apply_like(user_id, artist_key, title_key)
            progress.changed |= self._count_like(outcome, result)

        removed = await store.remove_unloved_without_like(user_id)
        result.removed += removed
        progress.changed |= removed > 0

        retried = await store.retry_failed_after_full_read(user_id)
        result.retried_failed += retried
        progress.changed |= retried > 0

    @staticmethod
    def _count_like(outcome: LikeWriteResult, result: LovedTurnResult) -> bool:
        """Cuenta el resultado del escritor; devuelve si cambia la tarjeta."""
        if outcome is LikeWriteResult.IMPORTED:
            result.likes_imported += 1
        elif outcome is LikeWriteResult.ALREADY_LIKED:
            result.likes_already += 1
        elif outcome is LikeWriteResult.ABORTED_SIGNAL_GONE:
            result.likes_signal_gone += 1
        else:
            result.likes_not_applicable += 1
        return outcome in RESULTS_THAT_CHANGE_CARD

    async def _notify_if_changed(self, user_id: uuid.UUID, changed: bool, result: LovedTurnResult) -> None:
        if not changed:
            return
        try:
            await self._notify(user_id)
        except Exception as error:
            logger.warning("Falló el aviso de loved de un usuario: %s", type(error).__name__)
            return
        result.notifications += 1

    async def run_phase_b(self, result: LovedTurnResult, db_now: Callable[[], Awaitable[datetime]]) -> None:
        """Paso 6: resuelve el lote global, con tope de tiempo y corte por disyuntor.

        `db_now` lee la hora de la base de datos; la pone `run_turn` (o la inyectada en el constructor).
        """
        if self._resolver is None:
            raise RuntimeError("La fase B necesita resolver.")
        settings = self._settings
        started = self._monotonic()
        try:
            batch = await self._item_store.next_batch(settings.resolutions_per_turn)
        except _DATABASE_DOWN:
            result.errors += 1
            logger.warning("Sin base de datos al elegir el lote de loved; se corta la fase B.")
            return
        changed_users: set[uuid.UUID] = set()
        try:
            await self._resolve_batch(batch, started, result, changed_users, db_now)
        finally:
            # Barrido de lo que quede sin avisar (p. ej. al cortar a mitad de un ítem): ya está confirmado.
            await self._notify_pending(changed_users, result)

    async def _notify_pending(self, changed_users: set[uuid.UUID], result: LovedTurnResult) -> None:
        """Avisa a los usuarios pendientes y los vacía, para que un ítem no se avise dos veces."""
        pending = list(changed_users)
        changed_users.clear()
        for user_id in pending:
            await self._notify_if_changed(user_id, True, result)

    async def _resolve_batch(
        self,
        batch: list[LovedItem],
        started: float,
        result: LovedTurnResult,
        changed_users: set[uuid.UUID],
        db_now: Callable[[], Awaitable[datetime]],
    ) -> None:
        for item in batch:
            if self._monotonic() - started >= self._settings.resolution_step_budget_seconds:
                result.step_budget_exhausted = True
                return
            try:
                keep_going = await self._resolve_item(item, result, changed_users, db_now)
            except TracksBusyError:
                result.errors += 1
                logger.warning(
                    "Pistas ocupadas o en interbloqueo con un merge en la fase B de loved; "
                    "el ítem queda para el turno siguiente."
                )
                continue
            except _DATABASE_DOWN:
                result.errors += 1
                logger.warning("Sin base de datos en la fase B de loved; se corta.")
                return
            except Exception as error:
                result.errors += 1
                logger.warning("Falló la resolución de un loved: %s", type(error).__name__)
                if not await self._settle_transient_safety_net(item, result, changed_users, db_now):
                    return
                keep_going = True
            # El aviso sale en cuanto el ítem cambia la tarjeta, no al final de la fase.
            await self._notify_pending(changed_users, result)
            if not keep_going:
                return

    async def _settle_transient_safety_net(
        self,
        item: LovedItem,
        result: LovedTurnResult,
        changed_users: set[uuid.UUID],
        db_now: Callable[[], Awaitable[datetime]],
    ) -> bool:
        """Red de seguridad: anota TRANSIENT para que el ítem no se repita sin fin.

        Devuelve False si ni eso se pudo."""
        try:
            now = await db_now()
            settled = await self._item_store.settle(
                item, LovedOutcome(LovedOutcomeKind.TRANSIENT), now=now, jitter=self._jitter()
            )
        except Exception as error:
            logger.warning("Falló la red de seguridad de loved; se corta la fase B: %s", type(error).__name__)
            return False
        if settled:
            result.transient += 1
            changed_users.add(item.user_id)
        return True

    async def _resolve_item(
        self,
        item: LovedItem,
        result: LovedTurnResult,
        changed_users: set[uuid.UUID],
        db_now: Callable[[], Awaitable[datetime]],
    ) -> bool:
        """Resuelve un ítem (con reintentos por espaciado); devuelve False si hay que cortar la fase B."""
        attempts = 1 + self._settings.spacing_retry_max
        for attempt in range(attempts):
            now = await db_now()
            resolved = await self._resolver.resolve(item, now=now, jitter=self._jitter())
            outcome = resolved.outcome
            kind = outcome.kind
            if resolved.settled and kind is not LovedOutcomeKind.WAIT:
                changed_users.add(item.user_id)
            if resolved.settled and kind is LovedOutcomeKind.RESOLVED:
                await self._apply_immediate_like(item, result, changed_users)
            if kind is LovedOutcomeKind.SPACING:
                if attempt + 1 < attempts:
                    wait = outcome.wait_seconds
                    delay = MAX_SPACING_SLEEP_SECONDS if wait is None else min(wait, MAX_SPACING_SLEEP_SECONDS)
                    await self._sleep(max(delay, 0))
                    continue
                result.spacing += 1
                return True
            if kind is LovedOutcomeKind.RATE_LIMITED:
                result.provider_halted = True
                return False
            self._count_outcome(kind, result)
            return True
        return True

    async def _apply_immediate_like(
        self, item: LovedItem, result: LovedTurnResult, changed_users: set[uuid.UUID]
    ) -> None:
        try:
            outcome = await self._like_writer.apply_like(item.user_id, item.artist_key, item.title_key)
        except _DATABASE_DOWN:
            # Sin esto la captura genérica de abajo lo tomaría por un fallo del like y no cortaría la fase B.
            raise
        except Exception as error:
            # El paso 3c del turno siguiente reintenta el like de un ítem resuelto sin like.
            result.errors += 1
            logger.warning("Falló el like inmediato de loved: %s", type(error).__name__)
            return
        if self._count_like(outcome, result):
            changed_users.add(item.user_id)

    @staticmethod
    def _count_outcome(kind: LovedOutcomeKind, result: LovedTurnResult) -> None:
        if kind is LovedOutcomeKind.RESOLVED:
            result.resolved += 1
        elif kind is LovedOutcomeKind.NEEDS_PICK:
            result.needs_pick += 1
        elif kind is LovedOutcomeKind.NO_MATCH:
            result.no_match += 1
        elif kind is LovedOutcomeKind.TRANSIENT:
            result.transient += 1
        elif kind is LovedOutcomeKind.NO_BUDGET:
            result.no_budget += 1
        elif kind is LovedOutcomeKind.WAIT:
            result.waits += 1
