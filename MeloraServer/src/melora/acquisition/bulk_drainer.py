"""El drenador de descargas masivas, un turno (m14 §3.4 y §13; S5a).

Esta pieza es el núcleo **sin proveedor**: asentar lo que ya terminó, purgar
lotes viejos y reintentar la admisión de lo que esperaba cupo. Los pasos
`identity` y `materialization` (S5b) y el bucle de *lifespan* (S5c) se añaden
encima; `run_turn` no tiene bucle ni espera, para que una prueba de integración
lo accione igual que accionó el worker de MusicBrainz.

Dos conexiones, a propósito (m14 §3.4):

- una **dedicada** cuya transacción dura todo el turno, toma la clave 9 y no
  escribe nada (solo lee, para decidir qué hacer);
- cada escritura de un item va en su **propia transacción corta**, con la
  clave 5 del dueño cuando admite. La 9 nunca se pide desde una transacción que
  tenga la 5.

Cada item se trata por separado: si uno falla por la base de datos, se registra
y el resto del turno sigue; el siguiente turno lo recoge.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import bulk_store, store
from melora.acquisition.bulk_service import admit_track
from melora.acquisition.bulk_store import DrainCandidate
from melora.acquisition.models import (
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    JobState,
)
from melora.acquisition.service import AcquisitionService
from melora.data.advisory_lock import try_acquire_bulk_drainer_lock
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role, has_permission
from melora.matching import store as matching_store
from melora.matching.models import ResolutionState
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

#: Cuántos items `active` con job terminal se asientan por turno. Asentar es
#: barato y no gasta el presupuesto de admisiones (`batch`), pero tiene tope
#: para que un lote enorme recién terminado no alargue un turno sin límite.
_SETTLE_LIMIT = 200

_ACTIVE_ACCOUNT_STATUS = "active"


@dataclass(frozen=True, slots=True)
class BulkDrainSettings:
    """Ajustes del drenador (m14 §3.4). Los de proveedor los usa S5b."""

    interval_seconds: float = 5
    batch: int = 10
    provider_min_interval_seconds: float = 6
    provider_call_timeout_seconds: float = 15
    enabled: bool = True
    purge_after_days: int = 30


@dataclass(slots=True)
class DrainTurnResult:
    """Recuento de un turno. `lock_skipped` es el único campo con sentido si
    otro proceso tenía la clave 9: no se hizo nada más.
    """

    lock_skipped: bool = False
    fulfilled: int = 0
    failed: int = 0
    admitted: int = 0
    still_deferred: int = 0
    needs_pick: int = 0
    cancelled_permission_revoked: int = 0
    bulks_finished: int = 0
    bulks_purged: int = 0
    #: Items que no se pudieron tratar por un fallo de base de datos; se
    #: reintentan en el siguiente turno.
    errors: int = 0


class BulkDrainer:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        acquisition: AcquisitionService,
        permission_store: PermissionStore,
        settings: BulkDrainSettings,
        clock: Callable[[], datetime],
    ) -> None:
        self._engine = engine
        self._acquisition = acquisition
        self._permission_store = permission_store
        self._settings = settings
        self._clock = clock

    async def run_turn(self) -> DrainTurnResult:
        """Un turno completo: asentar, revisar `needs_pick`, reintentar la
        admisión, cerrar lotes sin nada en curso y purgar los viejos.
        """
        result = DrainTurnResult()
        async with self._engine.connect() as lock_connection:
            async with lock_connection.begin():
                if not await try_acquire_bulk_drainer_lock(lock_connection):
                    result.lock_skipped = True
                    return result
                await self._settle_finished_jobs(lock_connection, result)
                ready_picks = await self._review_needs_pick(lock_connection, result)
                due = await bulk_store.list_due_deferred_items(
                    lock_connection, now=self._clock(), per_user_limit=self._settings.batch
                )
                await self._admit_round_robin(lock_connection, [*ready_picks, *due], result)
                await self._finish_idle_bulks(lock_connection, result)
                await self._purge_old_bulks(result)
        return result

    async def _settle_finished_jobs(
        self, lock_connection: AsyncConnection, result: DrainTurnResult
    ) -> None:
        """Un job `available` cumple el item; cualquier otro final lo da por
        fallido. La clase es `previous_failure` (la que ya produce la admisión
        ante un job fallido, §3.1): no hay una clase propia de «la descarga
        falló» y añadirla exige migración; el cliente proyecta ambas igual.
        """
        settleable = await bulk_store.list_settleable_items(lock_connection, limit=_SETTLE_LIMIT)
        for candidate in settleable:
            if candidate.job_state == JobState.AVAILABLE.value:
                to_state, failure_class = BulkItemState.FULFILLED, None
            else:
                to_state, failure_class = BulkItemState.FAILED, BulkFailureClass.PREVIOUS_FAILURE
            changed = await self._transition(
                candidate.item_id, BulkItemState.ACTIVE, to_state, failure_class
            )
            if changed and to_state is BulkItemState.FULFILLED:
                result.fulfilled += 1
            elif changed:
                result.failed += 1

    async def _review_needs_pick(
        self, lock_connection: AsyncConnection, result: DrainTurnResult
    ) -> list[DrainCandidate]:
        """Devuelve los `needs_pick` cuya pista ya tiene identidad (para admitir).
        Los demás: expediente aún abierto, se dejan; expediente cerrado sin
        identidad, `failed(pick_dismissed)`.

        La identidad se mira primero y siempre: otro usuario pudo confirmarla
        (la pool es compartida) mientras el expediente de este seguía abierto.
        """
        ready: list[DrainCandidate] = []
        for entry in await bulk_store.list_needs_pick_items(lock_connection):
            item = entry.candidate.item
            if item.track_id is None:
                continue
            if await matching_store.confirmed_identity_of(lock_connection, item.track_id) is not None:
                ready.append(entry.candidate)
            elif entry.resolution_state != ResolutionState.NEEDS_CHOICE.value:
                changed = await self._transition(
                    item.id,
                    BulkItemState.NEEDS_PICK,
                    BulkItemState.FAILED,
                    BulkFailureClass.PICK_DISMISSED,
                )
                if changed:
                    result.failed += 1
        return ready

    async def _admit_round_robin(
        self, lock_connection: AsyncConnection, candidates: list[DrainCandidate], result: DrainTurnResult
    ) -> None:
        """Hasta `batch` admisiones por turno, **un item por usuario y vuelta**
        (reparto barato; la equidad de verdad es M15). Cada usuario va por lote
        más antiguo y `position`. Si la cuota de un usuario sigue llena, el
        resto de sus items no se intenta este turno: seguirían igual de llenos.
        """
        queues: dict[uuid.UUID, list[DrainCandidate]] = {}
        for candidate in sorted(candidates, key=_drain_order):
            queues.setdefault(candidate.user_id, []).append(candidate)

        budget = self._settings.batch
        quota_full: set[uuid.UUID] = set()
        while budget > 0:
            took_any = False
            for user_id, queue in queues.items():
                if budget == 0:
                    break
                if user_id in quota_full or not queue:
                    continue
                candidate = queue.pop(0)
                budget -= 1
                took_any = True
                if await self._admit_one(lock_connection, candidate, result):
                    quota_full.add(user_id)
            if not took_any:
                break

    async def _admit_one(
        self, lock_connection: AsyncConnection, candidate: DrainCandidate, result: DrainTurnResult
    ) -> bool:
        """Devuelve verdadero si la cuota del usuario sigue llena."""
        item = candidate.item
        try:
            if not await self._may_request_downloads(lock_connection, candidate.user_id):
                changed = await self._transition(
                    item.id,
                    item.state,
                    BulkItemState.CANCELLED,
                    BulkFailureClass.PERMISSION_REVOKED,
                )
                if changed:
                    result.cancelled_permission_revoked += 1
                return False
            return await self._admit_in_own_transaction(candidate, result)
        except DatabaseUnavailableError:
            logger.warning(
                "El drenador no pudo tratar el item %s de un lote; se reintenta en el "
                "siguiente turno (item_id=%s)",
                item.id,
                item.id,
            )
            result.errors += 1
            return False

    async def _may_request_downloads(self, lock_connection: AsyncConnection, user_id: uuid.UUID) -> bool:
        """m14 §13.1: el usuario sigue activo y conserva `downloads.request`.
        Se pregunta por item, justo antes de admitir.
        """
        standing = await bulk_store.read_user_standing(lock_connection, user_id=user_id)
        if standing is None:
            return False
        role, status = standing
        if status != _ACTIVE_ACCOUNT_STATUS:
            return False
        try:
            effective = await self._permission_store.load(user_id, Role(role))
        except UnknownUserError:
            return False
        return has_permission(effective.permissions, Permission.DOWNLOADS_REQUEST)

    async def _admit_in_own_transaction(
        self, candidate: DrainCandidate, result: DrainTurnResult
    ) -> bool:
        async with self._engine.begin() as connection:
            await store.lock_active_request_quota(connection, user_id=candidate.user_id)
            current = await bulk_store.lock_item(connection, item_id=candidate.item.id)
            if (
                current is None
                or current.state is not candidate.item.state
                or current.track_id is None
                or current.variant_key is None
            ):
                return False
            admitted = await admit_track(
                self._acquisition,
                connection,
                user_id=candidate.user_id,
                position=current.position,
                track_id=current.track_id,
                variant_key=current.variant_key,
            )
            if admitted is None:
                await bulk_store.transition_item(
                    connection,
                    item_id=current.id,
                    from_state=current.state,
                    to_state=BulkItemState.FULFILLED,
                )
                result.fulfilled += 1
                return False
            unchanged = (
                admitted.state is current.state
                and admitted.deferred_reason is current.deferred_reason
            )
            if not unchanged:
                await bulk_store.transition_item(
                    connection,
                    item_id=current.id,
                    from_state=current.state,
                    to_state=admitted.state,
                    deferred_reason=admitted.deferred_reason,
                    failure_class=admitted.failure_class,
                    job_id=admitted.job_id,
                    resolution_id=admitted.resolution_id,
                )
            _count_admission(result, admitted.state)
            return admitted.deferred_reason is BulkDeferredReason.QUOTA

    async def _finish_idle_bulks(self, lock_connection: AsyncConnection, result: DrainTurnResult) -> None:
        for bulk_id in await bulk_store.list_idle_active_bulk_ids(lock_connection):
            async with self._engine.begin() as connection:
                if await bulk_store.mark_bulk_finished(connection, bulk_id=bulk_id):
                    result.bulks_finished += 1

    async def _purge_old_bulks(self, result: DrainTurnResult) -> None:
        cutoff = self._clock() - timedelta(days=self._settings.purge_after_days)
        async with self._engine.begin() as connection:
            result.bulks_purged = await bulk_store.purge_closed_bulks(connection, cutoff=cutoff)

    async def _transition(
        self,
        item_id: uuid.UUID,
        from_state: BulkItemState,
        to_state: BulkItemState,
        failure_class: BulkFailureClass | None,
    ) -> bool:
        """Transición simple en su propia transacción, sin clave 5: no admite
        nada, y el comparar-y-cambiar deja ganar a una cancelación concurrente.
        """
        async with self._engine.begin() as connection:
            return await bulk_store.transition_item(
                connection,
                item_id=item_id,
                from_state=from_state,
                to_state=to_state,
                failure_class=failure_class,
            )


def _drain_order(candidate: DrainCandidate) -> tuple[datetime, int]:
    return (candidate.bulk_created_at, candidate.item.position)


def _count_admission(result: DrainTurnResult, state: BulkItemState) -> None:
    if state is BulkItemState.ACTIVE:
        result.admitted += 1
    elif state is BulkItemState.FAILED:
        result.failed += 1
    elif state is BulkItemState.NEEDS_PICK:
        result.needs_pick += 1
    else:
        result.still_deferred += 1
