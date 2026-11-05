"""Runner de la sincronización de loved de Last.fm (M22b S7, diseño en docs/specifications/m22b-s7-runner.md).

Esta pieza (S7-1) es sólo la fase A del turno: pasos 1-5 por usuario (§2.1). El bucle, el lock, la
fase B y el emisor real son otras piezas.

Logs [F6]: nunca el `LovedItem` ni nombres de artista/título; sólo el tipo de la excepción.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from melora.lastfm.loved_item_store import LovedItemStore
from melora.lastfm.loved_like_writer import LikeWriteResult, LovedLikeWriter
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LovedSyncRunnerSettings:
    interval_seconds: float = 30
    #: DM-8: ítems resueltos por turno en la fase B.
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
    notified_users: int = 0


@dataclass(slots=True)
class _UserProgress:
    """Si algún paso del usuario ya cambió la tarjeta; sobrevive a un fallo posterior."""

    changed: bool = False


class LovedSyncRunner:
    def __init__(
        self,
        *,
        item_store: LovedItemStore,
        like_writer: LovedLikeWriter,
        notify: Callable[[uuid.UUID], Awaitable[None]],
        settings: LovedSyncRunnerSettings,
    ) -> None:
        self._item_store = item_store
        self._like_writer = like_writer
        self._notify = notify
        self._settings = settings

    async def run_phase_a(self, seeded_before: datetime, result: LovedTurnResult) -> bool:
        """Pasos 1-5 para todos los usuarios; devuelve False si hay que saltarse la fase B."""
        try:
            user_ids = await self._item_store.users_to_sync()
        except DatabaseUnavailableError:
            logger.warning("Sin base de datos al listar usuarios de loved; se salta el turno.")
            return False
        for user_id in user_ids:
            result.users += 1
            progress = _UserProgress()
            try:
                await self._sync_user(user_id, seeded_before, result, progress)
            except DatabaseUnavailableError:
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
        """Cuenta el resultado del escritor; devuelve si cambia la tarjeta (R44)."""
        if outcome is LikeWriteResult.IMPORTED:
            result.likes_imported += 1
            return True
        if outcome is LikeWriteResult.ALREADY_LIKED:
            result.likes_already += 1
            return True
        if outcome is LikeWriteResult.ABORTED_SIGNAL_GONE:
            result.likes_signal_gone += 1
            return True
        result.likes_not_applicable += 1
        return False

    async def _notify_if_changed(self, user_id: uuid.UUID, changed: bool, result: LovedTurnResult) -> None:
        if not changed:
            return
        try:
            await self._notify(user_id)
        except Exception as error:
            logger.warning("Falló el aviso de loved de un usuario: %s", type(error).__name__)
            return
        result.notified_users += 1
