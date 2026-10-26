"""El drenador de descargas masivas, un turno (m14 §3.4 y §13; S5a).

Asentar lo que ya terminó, purgar lotes viejos, reintentar la admisión de lo
que esperaba cupo (S5a) y los dos pasos que hablan con el proveedor, `identity`
y `materialization` (S5b). `run_turn` no tiene bucle ni espera entre turnos,
para que una prueba de integración lo accione igual que accionó el worker de
MusicBrainz; el bucle es `run_forever` y lo arranca el *lifespan* (S5c).

Dos conexiones, a propósito (m14 §3.4):

- una **dedicada** que sostiene la clave 9 **de sesión** durante todo el turno
  (en `AUTOCOMMIT`: ninguna transacción larga) y no escribe nada (solo lee,
  para decidir qué hacer);
- cada escritura de un item va en su **propia transacción corta**, con la
  clave 5 del dueño cuando admite. La 9 nunca se pide desde una transacción que
  tenga la 5.

Cada item se trata por separado: si uno falla por la base de datos, se registra
y el resto del turno sigue; el siguiente turno lo recoge.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TypeVar

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import bulk_store, own_pause, store
from melora.acquisition.bulk_service import admit_track
from melora.acquisition.bulk_store import BulkItemSnapshot, DrainCandidate
from melora.acquisition.models import (
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    JobState,
)
from melora.acquisition.service import AcquisitionService
from melora.acquisition.visible_tracks import find_visible_catalog_tracks
from melora.audit.search_result_audit import (
    SEARCH_RESULT_CAP_WINDOW,
    SearchResultDailyCapReachedError,
    count_search_result_downloads,
    next_search_result_slot_at,
)
from melora.catalog.materialization import (
    IncompleteVideoDetailsError,
    MaterializationPlan,
    MissingDurationError,
    NotOfficialVideoError,
    VideoNotAudioError,
    plan_materialization,
)
from melora.catalog.search_result_materialization import (
    materialize_planned_on,
    prepare_materialization_plan,
)
from melora.data.advisory_lock import try_hold_bulk_drainer_lock
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role, has_permission
from melora.matching import store as matching_store
from melora.matching.models import ResolutionState
from melora.matching.service import ResolutionService
from melora.media.artwork_store import ArtworkStore
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import MusicCatalogProvider
from melora.providers.errors import ProviderError, RateLimited

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

#: Cuántos items `active` con job terminal se asientan por turno. Asentar es
#: barato y no gasta el presupuesto de admisiones (`batch`), pero tiene tope
#: para que un lote enorme recién terminado no alargue un turno sin límite.
_SETTLE_LIMIT = 200

#: Tope de `needs_pick` que se revisan por turno: por usuario y en total.
_NEEDS_PICK_PER_USER_LIMIT = 100
_NEEDS_PICK_REVIEW_LIMIT = 500

_ACTIVE_ACCOUNT_STATUS = "active"

#: Tras 5 fallos transitorios del proveedor el item pasa a `failed` (m14 §3.4).
_MAX_PROVIDER_ATTEMPTS = 5

#: Primer reintento a 60 s y luego se duplica (60, 120, 240, 480): diez veces el
#: ritmo mínimo entre llamadas (6 s), para no volver a una caída del proveedor
#: antes de que haya tenido tiempo de recuperarse, y con 5 intentos el item se
#: rinde en unos quince minutos en vez de reintentar para siempre.
_RETRY_BACKOFF_BASE_SECONDS = 60

#: Freno tras `RateLimited` (ADR-0005 §13): 60 s y se duplica en cada 429
#: seguido hasta 30 minutos; una llamada que sale bien lo reinicia. Sin esto el
#: drenador volvería a un proveedor que acaba de limitarlo en cada turno.
_RATE_LIMIT_COOLDOWN_BASE_SECONDS = 60
_RATE_LIMIT_COOLDOWN_CAP_SECONDS = 30 * 60

#: Rechazos de D-153: el vídeo no es descargable, y reintentar no lo cambia.
_MATERIALIZATION_REJECTIONS = (
    NotOfficialVideoError,
    VideoNotAudioError,
    MissingDurationError,
    IncompleteVideoDetailsError,
)

#: Estados de un item hermano (misma pista, mismo lote) que ya cubren la pista.
_SIBLING_STATES_THAT_COVER_THE_TRACK = frozenset(
    {
        BulkItemState.DEFERRED,
        BulkItemState.NEEDS_PICK,
        BulkItemState.ACTIVE,
        BulkItemState.FULFILLED,
    }
)

_DATABASE_NOW_SQL = text("SELECT now()")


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
    #: Fallos transitorios del proveedor que quedaron programados para reintento.
    retry_scheduled: int = 0
    #: Verdadero si el proveedor limitó el ritmo: no se le llamó más este turno.
    provider_halted: bool = False
    bulks_finished: int = 0
    bulks_purged: int = 0
    #: Items que no se pudieron tratar por un fallo de base de datos; se
    #: reintentan en el siguiente turno.
    errors: int = 0


async def run_forever(
    drainer: "BulkDrainer",
    settings: BulkDrainSettings,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> None:
    """Un turno tras otro hasta que lo cancelen (S5c).

    Entre turnos espera `interval_seconds` **o** a `drainer.wake()` (lo que
    ocurra antes): "Reanudar todo" adelanta el turno en vez de esperar al sondeo.
    Con `sleep` inyectado (pruebas) se espera solo eso.

    Un turno que falla se registra y el bucle sigue: un fallo transitorio de
    base de datos no puede dejar el drenador muerto hasta el próximo reinicio.
    `CancelledError` hereda de `BaseException`, así que `except Exception` no
    la traga y el apagado funciona.
    """
    while True:
        try:
            await drainer.run_turn()
        except Exception:
            logging.getLogger(__name__).exception("Falló un turno del drenador de lotes.")
        if sleep is not None:
            await sleep(settings.interval_seconds)
            continue
        await drainer.wait_for_wake(settings.interval_seconds)


class BulkDrainer:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        acquisition: AcquisitionService,
        permission_store: PermissionStore,
        settings: BulkDrainSettings,
        clock: Callable[[], datetime],
        resolution: ResolutionService,
        catalog_provider: Callable[[], MusicCatalogProvider],
        search_result_daily_cap: int,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        artwork_store: ArtworkStore | None = None,
    ) -> None:
        """`catalog_provider` es una fábrica, como en `ResolutionService`: el
        proveedor real no se construye hasta que se necesita. `sleep` y `clock`
        se inyectan para que las pruebas midan el ritmo sin esperar.
        """
        self._engine = engine
        self._acquisition = acquisition
        self._permission_store = permission_store
        self._settings = settings
        self._clock = clock
        self._resolution = resolution
        self._catalog_provider = catalog_provider
        self._search_result_daily_cap = search_result_daily_cap
        self._sleep = sleep
        self._artwork_store = artwork_store
        #: Ritmo global del drenador: sobrevive de un turno a otro (en memoria).
        self._last_provider_call_at: datetime | None = None
        #: Freno por `RateLimited`: sobrevive de un turno a otro y se alarga con
        #: cada 429 seguido. Como el ritmo y el cursor, vive en la memoria de
        #: este proceso: la clave 9 solo impide dos drenadores a la vez, no los
        #: comparte; Melora despliega UNA réplica de `api` (m14 §3.4).
        self._halted_until: datetime | None = None
        self._consecutive_rate_limits = 0
        #: Último usuario que gastó presupuesto: de ahí arranca el siguiente turno.
        self._last_served_user_id: uuid.UUID | None = None
        #: Orden en que se recorrieron los usuarios el turno anterior, para
        #: rotar bien cuando el último servido ya no tiene candidatos.
        self._previous_turn_user_order: list[uuid.UUID] = []
        self._wake_requested = asyncio.Event()

    def wake(self) -> None:
        """Pide un turno ya. Vive en el proceso `api`, como el drenador."""
        self._wake_requested.set()

    async def wait_for_wake(self, timeout_seconds: float) -> None:
        """Espera a `wake()` o al plazo. Limpia la señal al salir: un `wake()`
        durante un turno se conserva hasta esta espera y adelanta el siguiente.
        """
        try:
            await asyncio.wait_for(self._wake_requested.wait(), timeout_seconds)
        except asyncio.TimeoutError:
            pass
        self._wake_requested.clear()

    async def run_turn(self) -> DrainTurnResult:
        """Un turno completo: asentar, revisar `needs_pick`, admitir e
        identificar/materializar lo que toca, cerrar lotes sin nada en curso y
        purgar los viejos.
        """
        result = DrainTurnResult()
        async with try_hold_bulk_drainer_lock(self._engine) as lock_connection:
            if lock_connection is None:
                result.lock_skipped = True
                return result
            await self._settle_finished_jobs(lock_connection, result)
            ready_picks = await self._review_needs_pick(lock_connection, result)
            due = await bulk_store.list_due_deferred_items(
                lock_connection, now=self._clock(), per_user_limit=self._settings.batch
            )
            needing_provider = await bulk_store.list_due_provider_items(
                lock_connection, now=self._clock(), per_user_limit=self._settings.batch
            )
            async def reread_provider_items() -> list[DrainCandidate]:
                return await bulk_store.list_due_provider_items(
                    lock_connection, now=self._clock(), per_user_limit=self._settings.batch
                )

            await self._drain_round_robin(
                lock_connection,
                [*ready_picks, *due, *needing_provider],
                result,
                reread_provider_items,
            )
            result.provider_halted = self._is_provider_halted()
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
            try:
                changed = await self._transition(
                    candidate.item_id, BulkItemState.ACTIVE, to_state, failure_class
                )
            except Exception:
                logger.exception(
                    "El drenador no pudo asentar un item (item_id=%s)", candidate.item_id
                )
                result.errors += 1
                continue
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
        for entry in await bulk_store.list_needs_pick_items(
            lock_connection,
            per_user_limit=_NEEDS_PICK_PER_USER_LIMIT,
            limit=_NEEDS_PICK_REVIEW_LIMIT,
        ):
            item = entry.candidate.item
            if item.track_id is None:
                continue
            try:
                if (
                    await matching_store.confirmed_identity_of(lock_connection, item.track_id)
                    is not None
                ):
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
            except Exception:
                logger.exception(
                    "El drenador no pudo revisar un needs_pick (item_id=%s)", item.id
                )
                result.errors += 1
        return ready

    async def _drain_round_robin(
        self,
        lock_connection: AsyncConnection,
        candidates: list[DrainCandidate],
        result: DrainTurnResult,
        reread_provider_items: Callable[[], Awaitable[list[DrainCandidate]]],
    ) -> None:
        """Hasta `batch` items por turno, **un item por usuario y vuelta**
        (reparto barato; la equidad de verdad es M15). Si la cuota de un usuario sigue llena, el
        resto de sus items no se intenta este turno: seguirían igual de llenos.
        Los usuarios entran al reparto por `_user_start_order`; dentro de cada
        uno el orden es el de `_in_admission_order`.

        Un solo presupuesto para admisión, identidad y materialización: un item
        cuesta una unidad sea cual sea su paso. Separarlos dejaría a un lote
        de externas sin mapear (todo proveedor, 6 s por llamada) sin turno
        mientras haya admisiones, o al revés; así cada usuario avanza por su
        orden de posición y el turno queda acotado en tiempo por
        `batch * (ritmo + plazo)`. Los items que necesitan al proveedor, una vez
        que este limitó el ritmo, se saltan **sin gastar presupuesto**.

        Los candidatos de proveedor se **releen tras cada item de proveedor**
        (D-243): una llamada tarda 6-12 s, un turno puede durar minutos y una
        rotación del usuario en mitad cambia `position`; con la lista tomada al
        principio no se vería hasta el turno siguiente. Se relee siempre y no
        solo con `wake()` pendiente porque la lectura es una consulta acotada
        por `batch` frente a una llamada de varios segundos, y así también se
        ve lo que cambie sin pasar por la ruta (otro proceso, cancelaciones).
        Las admisiones (sin proveedor) son transacciones baratas dentro del
        mismo turno corto y no necesitan relectura.
        """
        queues: dict[uuid.UUID, list[DrainCandidate]] = {}
        for candidate in sorted(candidates, key=_user_start_order):
            queues.setdefault(candidate.user_id, []).append(candidate)
        for queue in queues.values():
            queue[:] = _in_admission_order(queue)
        queues = self._rotated_after_last_served(queues)

        budget = self._settings.batch
        quota_full: set[uuid.UUID] = set()
        processed_item_ids: set[uuid.UUID] = set()
        while budget > 0:
            took_any = False
            for user_id, queue in queues.items():
                if budget == 0:
                    break
                if user_id in quota_full or not queue:
                    continue
                candidate = queue.pop(0)
                took_any = True
                if self._is_provider_halted() and _needs_provider(candidate.item):
                    continue
                spends_provider = _needs_provider(candidate.item)
                budget -= 1
                self._last_served_user_id = user_id
                processed_item_ids.add(candidate.item.id)
                if await self._drain_one(lock_connection, candidate, result):
                    quota_full.add(user_id)
                    if not spends_provider:
                        # Una admisión rechazada por cupo es una transacción
                        # barata: no puede dejar sin turno a los usuarios de
                        # detrás. Con proveedor sí cuenta: gastó ritmo y plazo.
                        budget += 1
                if spends_provider:
                    await self._refresh_provider_candidates(
                        queues, processed_item_ids, reread_provider_items
                    )
            if not took_any:
                break

    async def _refresh_provider_candidates(
        self,
        queues: dict[uuid.UUID, list[DrainCandidate]],
        processed_item_ids: set[uuid.UUID],
        reread_provider_items: Callable[[], Awaitable[list[DrainCandidate]]],
    ) -> None:
        """Sustituye, en la cola de cada usuario ya presente en el turno, sus
        candidatos de proveedor por los recién leídos (sin los ya tratados). Los
        usuarios nuevos esperan al turno siguiente: añadirlos aquí cambiaría el
        reparto en mitad de la vuelta. Si la lectura falla se sigue con la lista
        anterior: el turno no debe abortarse por una relectura.
        """
        try:
            fresh = await reread_provider_items()
        except (DatabaseUnavailableError, SQLAlchemyError):
            logger.warning("El drenador no pudo releer los candidatos de proveedor.")
            return
        fresh_by_user: dict[uuid.UUID, list[DrainCandidate]] = {}
        for candidate in fresh:
            if candidate.item.id not in processed_item_ids:
                fresh_by_user.setdefault(candidate.user_id, []).append(candidate)
        for user_id, queue in queues.items():
            kept = [candidate for candidate in queue if not _needs_provider(candidate.item)]
            queue[:] = _in_admission_order([*kept, *fresh_by_user.get(user_id, [])])

    def _rotated_after_last_served(
        self, queues: dict[uuid.UUID, list[DrainCandidate]]
    ) -> dict[uuid.UUID, list[DrainCandidate]]:
        """Empieza por el usuario siguiente al último que gastó presupuesto en el
        turno anterior, para que el orden por lote más antiguo no deje siempre
        al final a los demás. Si ese usuario ya no tiene candidatos, el
        siguiente es el primero que le seguía **en el orden del turno anterior**
        y sigue presente; sin eso volvería a la cabeza y los de siempre
        acapararían. Vive en memoria del proceso (m14 §3.4: una sola réplica).
        """
        user_ids = list(queues)
        previous_order = self._previous_turn_user_order
        self._previous_turn_user_order = user_ids
        last_served = self._last_served_user_id
        if last_served is None:
            return queues
        if last_served in queues:
            start = user_ids.index(last_served) + 1
        elif last_served in previous_order:
            position = previous_order.index(last_served)
            following = previous_order[position + 1 :] + previous_order[:position]
            first_present = next((user_id for user_id in following if user_id in queues), None)
            if first_present is None:
                return queues
            start = user_ids.index(first_present)
        else:
            return queues
        rotated = user_ids[start:] + user_ids[:start]
        self._previous_turn_user_order = rotated
        return {user_id: queues[user_id] for user_id in rotated}

    async def _drain_one(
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
            if not _needs_provider(item):
                return await self._admit_in_own_transaction(candidate, result)
            if item.track_id is None:
                return await self._materialize(lock_connection, candidate, result)
            return await self._identify(lock_connection, candidate, result)
        except (DatabaseUnavailableError, SQLAlchemyError):
            logger.warning(
                "El drenador no pudo tratar un item de un lote por la base de datos; "
                "cuenta como intento (item_id=%s)",
                item.id,
            )
        except Exception:
            logger.exception(
                "El drenador no pudo tratar un item de un lote; cuenta como intento "
                "(item_id=%s)",
                item.id,
            )
        # Sin esto, un item que falla siempre (tras haber llamado ya al proveedor)
        # se repetiría cada turno para siempre, o su excepción abortaría el turno
        # de todos los usuarios. `CancelledError` no es `Exception` y sigue su camino.
        result.errors += 1
        await self._schedule_retry_or_log(candidate, result)
        return False

    async def _schedule_retry_or_log(
        self, candidate: DrainCandidate, result: DrainTurnResult
    ) -> None:
        try:
            await self._schedule_retry(candidate, result)
        except Exception:
            logger.exception(
                "El drenador no pudo programar el reintento de un item (item_id=%s)",
                candidate.item.id,
            )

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

    async def _is_paused_under_key_5(
        self, connection: AsyncConnection, user_id: uuid.UUID
    ) -> bool:
        """ADR-0028 §1: una diferida de un usuario en pausa sigue en pausa. El
        filtro del listado se evaluó antes de la clave 5 y la identidad o la
        materialización pueden tardar una llamada entera al proveedor; pausar
        también toma la clave 5, así que esta lectura simple ya es firme. Sin
        fila de planificador, no está en pausa. El item se deja como estaba y no
        cuenta intento.
        """
        return bool(await own_pause.read_is_paused(connection, user_id=user_id))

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
            if await self._is_paused_under_key_5(connection, candidate.user_id):
                return False
            # La identidad pudo tardar hasta una llamada entera al proveedor: el
            # permiso se repite aquí, con el item ya bloqueado.
            if not await self._may_request_downloads(connection, candidate.user_id):
                await bulk_store.transition_item(
                    connection,
                    item_id=current.id,
                    from_state=current.state,
                    to_state=BulkItemState.CANCELLED,
                    failure_class=BulkFailureClass.PERMISSION_REVOKED,
                )
                result.cancelled_permission_revoked += 1
                return False
            # Un `needs_pick` puede colgar de un lote `finished` (resto de datos
            # viejos o carrera). Admitirlo lo vuelve vivo, y el drenador solo
            # recorre lotes activos: se reabre en esta misma transacción. Si el
            # usuario ya tiene otro lote activo para esa lista no se puede
            # (índice único): el nuevo cubre la lista y este pick, que nadie
            # volvería a mirar, se cierra como `failed(pick_dismissed)`.
            if current.state is BulkItemState.NEEDS_PICK and not await bulk_store.reopen_finished_bulk(
                connection, bulk_id=current.bulk_id
            ):
                changed = await bulk_store.transition_item(
                    connection,
                    item_id=current.id,
                    from_state=current.state,
                    to_state=BulkItemState.FAILED,
                    failure_class=BulkFailureClass.PICK_DISMISSED,
                )
                if changed:
                    result.failed += 1
                return False
            return await self._admit_locked(connection, candidate, current, result)

    async def _admit_locked(
        self,
        connection: AsyncConnection,
        candidate: DrainCandidate,
        current: BulkItemSnapshot,
        result: DrainTurnResult,
    ) -> bool:
        """Admisión con la clave 5 y el item ya bloqueados en `connection`;
        `current` tiene `track_id` y `variant_key`.
        """
        assert current.track_id is not None and current.variant_key is not None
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
            if admitted.job_id is not None:
                await store.recompute_effective_rank(
                    connection, user_id=candidate.user_id, job_ids=[admitted.job_id]
                )
        _count_admission(result, admitted.state)
        return admitted.deferred_reason is BulkDeferredReason.QUOTA

    async def _identify(
        self, lock_connection: AsyncConnection, candidate: DrainCandidate, result: DrainTurnResult
    ) -> bool:
        """Paso `identity` (m14 §3.4 punto 2). Devuelve verdadero si la cuota del
        usuario sigue llena.
        """
        item = candidate.item
        assert item.track_id is not None
        track_id = item.track_id
        # Otro usuario pudo confirmarla (la pool es compartida): sin llamada.
        if await matching_store.confirmed_identity_of(lock_connection, track_id) is not None:
            return await self._admit_in_own_transaction(candidate, result)
        try:
            requested = await self._call_provider(
                lambda: self._resolution.request(
                    track_id=track_id,
                    user_id=candidate.user_id,
                    session_id=candidate.created_session_id,
                )
            )
        except (ProviderError, TimeoutError):
            await self._schedule_retry(candidate, result)
            return False

        # `request` no deja pasar `RateLimited`: el resolvedor lo convierte en
        # `TRANSIENT_FAILURE` y lo señala aquí. Un 429 frena al proveedor y no
        # es un intento del item: no es culpa suya.
        if requested.rate_limited:
            self._halt_provider()
            return False

        state = requested.state
        if state is not ResolutionState.TRANSIENT_FAILURE:
            self._note_provider_success()
        if state in (ResolutionState.RESOLVED_AUTO, ResolutionState.RESOLVED_MANUAL):
            return await self._admit_in_own_transaction(candidate, result)
        if state is ResolutionState.NEEDS_CHOICE:
            changed = await self._transition(
                item.id,
                item.state,
                BulkItemState.NEEDS_PICK,
                None,
                resolution_id=requested.resolution_id,
            )
            if changed:
                result.needs_pick += 1
        elif state in (ResolutionState.NO_CANDIDATES, ResolutionState.INSUFFICIENT_METADATA):
            if await self._transition(
                item.id, item.state, BulkItemState.FAILED, BulkFailureClass.NO_MATCH
            ):
                result.failed += 1
        else:
            # TRANSIENT_FAILURE, y cualquier estado que `request` no debería
            # devolver: se trata como transitorio, que acota por intentos.
            if state is not ResolutionState.TRANSIENT_FAILURE:
                logger.warning(
                    "ResolutionService.request devolvió un estado inesperado (state=%s)",
                    state.value,
                )
            await self._schedule_retry(candidate, result)
        return False

    async def _materialize(
        self, lock_connection: AsyncConnection, candidate: DrainCandidate, result: DrainTurnResult
    ) -> bool:
        """Paso `materialization` (m14 §3.4 punto 3) de una externa sin pista.
        Devuelve verdadero si la cuota del usuario sigue llena.
        """
        item = candidate.item
        video_id = item.external_video_id
        assert video_id is not None  # `ck_bulk_download_item_identity`
        user_id = candidate.user_id

        # Quizá otro usuario (o este) ya la dio de alta: sin proveedor ni tope.
        mapped = await find_visible_catalog_tracks(
            lock_connection, user_id=user_id, video_ids=[video_id]
        )
        if video_id in mapped:
            return await self._finish_materialization(candidate, result, mapped[video_id], None)

        # Lectura previa del tope para no gastar una llamada al proveedor que la
        # transacción del item rechazaría; el tope de verdad se repite dentro.
        database_now = await lock_connection.scalar(_DATABASE_NOW_SQL)
        used = await count_search_result_downloads(lock_connection, user_id, database_now)
        if used >= self._search_result_daily_cap:
            wake_at = await self._cap_release_at(lock_connection, user_id, database_now)
            await self._postpone_for_daily_cap(candidate, wake_at, result)
            return False

        provider = self._catalog_provider()
        try:
            details = await self._call_provider(lambda: provider.get_song_details(video_id))
            # Validación pura (D-153) antes de la segunda llamada, que se
            # esperaría 6 s de ritmo por un vídeo que se va a rechazar.
            plan_materialization(details)
            # El ritmo y el plazo se aplican solo a la petición real del
            # planificador (crédito del artista); un plan local no espera.
            plan = await prepare_materialization_plan(
                self._engine,
                provider,
                details,
                run_request=self._call_provider,
                artwork_store=self._artwork_store,
            )
            self._note_provider_success()
        except RateLimited:
            self._halt_provider()
            return False
        except _MATERIALIZATION_REJECTIONS:
            if await self._transition(
                item.id,
                item.state,
                BulkItemState.FAILED,
                BulkFailureClass.MATERIALIZATION_REJECTED,
            ):
                result.failed += 1
            return False
        except (ProviderError, TimeoutError):
            await self._schedule_retry(candidate, result)
            return False
        return await self._finish_materialization(candidate, result, None, plan)

    async def _finish_materialization(
        self,
        candidate: DrainCandidate,
        result: DrainTurnResult,
        mapped_track_id: uuid.UUID | None,
        plan: MaterializationPlan | None,
    ) -> bool:
        """La transacción del item (m14 §3.4 punto 3): clave 5, item, permiso,
        alta (que cuenta el tope y **audita con el evento del clic**), pista del
        item y admisión. La admisión va **después** de la auditoría para que el
        tope ya cuente esta alta.
        """
        user_id = candidate.user_id
        async with self._engine.begin() as connection:
            await store.lock_active_request_quota(connection, user_id=user_id)
            current = await bulk_store.lock_item(connection, item_id=candidate.item.id)
            if (
                current is None
                or current.state is not candidate.item.state
                or current.track_id is not None
            ):
                return False
            if await self._is_paused_under_key_5(connection, user_id):
                return False
            # Hubo llamadas al proveedor entre la comprobación del drenador y
            # aquí: el permiso se repite justo antes de gastar el tope.
            if not await self._may_request_downloads(connection, user_id):
                await bulk_store.transition_item(
                    connection,
                    item_id=current.id,
                    from_state=current.state,
                    to_state=BulkItemState.CANCELLED,
                    failure_class=BulkFailureClass.PERMISSION_REVOKED,
                )
                result.cancelled_permission_revoked += 1
                return False

            if plan is None:
                assert mapped_track_id is not None
                track_id = mapped_track_id
            else:
                try:
                    materialized = await materialize_planned_on(
                        connection,
                        plan,
                        user_id=user_id,
                        session_id=candidate.created_session_id,
                        cap=self._search_result_daily_cap,
                    )
                except SearchResultDailyCapReachedError:
                    database_now = await connection.scalar(_DATABASE_NOW_SQL)
                    wake_at = await self._cap_release_at(connection, user_id, database_now)
                    await self._postpone_for_daily_cap(candidate, wake_at, result, connection)
                    return False
                track_id = materialized.track_id

            variant_key = await store.track_variant_key(connection, track_id)
            if variant_key is None:
                raise DatabaseUnavailableError("La pista recién dada de alta no se puede leer.")
            if not await bulk_store.assign_track(
                connection, item_id=current.id, track_id=track_id, variant_key=variant_key
            ):
                return await self._finish_colliding_item(
                    connection, candidate, current, track_id, variant_key, result
                )
            current = replace(current, track_id=track_id, variant_key=variant_key)
            return await self._admit_locked(connection, candidate, current, result)

    async def _finish_colliding_item(
        self,
        connection: AsyncConnection,
        candidate: DrainCandidate,
        current: BulkItemSnapshot,
        track_id: uuid.UUID,
        variant_key: str,
        result: DrainTurnResult,
    ) -> bool:
        """Otro item del mismo lote ya tiene esa pista (`ux_bulk_download_item_track`).

        Si ese hermano sigue vivo o ya cumplió, este sobra: `fulfilled`. Si
        falló o se canceló, la pista no se pediría nunca por culpa de la
        deduplicación, así que se admite **sin dar la pista a este item** (el
        índice único lo impide) y el resultado se guarda aquí. Una espera
        (`deferred`) no se puede guardar así, porque sin `track_id` el item no
        volvería por admisión. Si espera por cupo, se pospone sin intento; si
        espera identidad (o es `needs_pick`), toma el final y la clase del
        hermano; cualquier otra espera cuenta un intento, que acota el bucle.
        Devuelve verdadero si la cuota del usuario sigue llena.
        """
        sibling = await bulk_store.sibling_for_track(
            connection, item_id=current.id, track_id=track_id, variant_key=variant_key
        )
        if sibling is not None and sibling[0] in _SIBLING_STATES_THAT_COVER_THE_TRACK:
            return await self._fulfil_in(connection, current, result)
        admitted = await admit_track(
            self._acquisition,
            connection,
            user_id=candidate.user_id,
            position=current.position,
            track_id=track_id,
            variant_key=variant_key,
        )
        if admitted is None:
            return await self._fulfil_in(connection, current, result)
        if admitted.state in (BulkItemState.ACTIVE, BulkItemState.FAILED):
            await bulk_store.transition_item(
                connection,
                item_id=current.id,
                from_state=current.state,
                to_state=admitted.state,
                failure_class=admitted.failure_class,
                job_id=admitted.job_id,
            )
            _count_admission(result, admitted.state)
            return False
        if admitted.deferred_reason is BulkDeferredReason.QUOTA:
            await bulk_store.postpone_item(
                connection,
                item_id=current.id,
                from_state=current.state,
                next_attempt_at=self._clock() + timedelta(seconds=_RETRY_BACKOFF_BASE_SECONDS),
            )
            result.still_deferred += 1
            return True
        waits_for_identity = (
            admitted.state is BulkItemState.NEEDS_PICK
            or admitted.deferred_reason is BulkDeferredReason.IDENTITY
        )
        if waits_for_identity and sibling is not None:
            # Sin `track_id` este item no volvería por la admisión sino por la
            # materialización, y chocaría otra vez para siempre. El hermano ya
            # cerró la pista: este toma su final y su clase.
            sibling_state, sibling_failure_class = sibling
            await bulk_store.transition_item(
                connection,
                item_id=current.id,
                from_state=current.state,
                to_state=sibling_state,
                failure_class=sibling_failure_class,
            )
            if sibling_state is BulkItemState.FAILED:
                result.failed += 1
            elif sibling_failure_class is BulkFailureClass.PERMISSION_REVOKED:
                result.cancelled_permission_revoked += 1
            return False
        await self._schedule_retry(candidate, result, connection)
        return False

    async def _fulfil_in(
        self, connection: AsyncConnection, current: BulkItemSnapshot, result: DrainTurnResult
    ) -> bool:
        await bulk_store.transition_item(
            connection,
            item_id=current.id,
            from_state=current.state,
            to_state=BulkItemState.FULFILLED,
        )
        result.fulfilled += 1
        return False

    async def _cap_release_at(
        self, connection: AsyncConnection, user_id: uuid.UUID, database_now: datetime
    ) -> datetime:
        """Cuándo caduca la fila más antigua de la ventana del tope. Sin filas en
        ella (tope 0 o a punto de caducar) se vuelve a mirar dentro de una
        ventana entera.
        """
        slot = await next_search_result_slot_at(connection, user_id, database_now)
        return slot if slot is not None else self._clock() + SEARCH_RESULT_CAP_WINDOW

    async def _postpone_for_daily_cap(
        self,
        candidate: DrainCandidate,
        wake_at: datetime,
        result: DrainTurnResult,
        connection: AsyncConnection | None = None,
    ) -> None:
        """`deferred(daily_cap)` hasta `wake_at`. No suma intento: esperar al
        tope no es un fallo del proveedor.
        """
        item = candidate.item
        if connection is None:
            async with self._engine.begin() as own:
                await self._postpone_for_daily_cap(candidate, wake_at, result, own)
            return
        await bulk_store.postpone_item(
            connection,
            item_id=item.id,
            from_state=item.state,
            next_attempt_at=wake_at,
            deferred_reason=BulkDeferredReason.DAILY_CAP,
        )
        result.still_deferred += 1

    async def _call_provider(self, call: Callable[[], Awaitable[_T]]) -> _T:
        """Una llamada al proveedor con el ritmo global y el plazo duro. El ritmo
        se mide desde que acabó la anterior (aunque fallara) hasta que empieza
        esta, así que nunca hay dos llamadas más juntas que el mínimo.
        """
        if self._last_provider_call_at is not None:
            elapsed = (self._clock() - self._last_provider_call_at).total_seconds()
            wait = self._settings.provider_min_interval_seconds - elapsed
            if wait > 0:
                await self._sleep(wait)
        try:
            return await asyncio.wait_for(
                call(), timeout=self._settings.provider_call_timeout_seconds
            )
        finally:
            self._last_provider_call_at = self._clock()

    def _note_provider_success(self) -> None:
        """Reinicia el freno. Lo llama quien sabe que la respuesta fue buena:
        que la llamada vuelva sin excepción no basta, porque `request` devuelve
        `TRANSIENT_FAILURE` (y el 429) sin lanzar.
        """
        self._consecutive_rate_limits = 0
        self._halted_until = None

    def _is_provider_halted(self) -> bool:
        return self._halted_until is not None and self._clock() < self._halted_until

    def _halt_provider(self) -> None:
        cooldown_seconds = min(
            _RATE_LIMIT_COOLDOWN_BASE_SECONDS * 2**self._consecutive_rate_limits,
            _RATE_LIMIT_COOLDOWN_CAP_SECONDS,
        )
        self._consecutive_rate_limits += 1
        self._halted_until = self._clock() + timedelta(seconds=cooldown_seconds)
        logger.warning(
            "El proveedor limita el ritmo: el drenador no lo llama durante %s s", cooldown_seconds
        )

    async def _schedule_retry(
        self,
        candidate: DrainCandidate,
        result: DrainTurnResult,
        connection: AsyncConnection | None = None,
    ) -> None:
        """Fallo transitorio: un intento más y vuelta a intentarlo con backoff
        exponencial; al quinto, `failed(provider_exhausted)`. Solo el drenador
        (clave 9) escribe `attempts`, así que el valor del candidato vale. Sirve
        a `deferred` y a `needs_pick`. Con `connection` (el item ya bloqueado
        por quien llama) no abre otra transacción, que se bloquearía a sí misma.
        """
        if connection is None:
            async with self._engine.begin() as own:
                await self._schedule_retry(candidate, result, own)
            return
        item = candidate.item
        attempts = item.attempts + 1
        if attempts >= _MAX_PROVIDER_ATTEMPTS:
            changed = await bulk_store.transition_item(
                connection,
                item_id=item.id,
                from_state=item.state,
                to_state=BulkItemState.FAILED,
                failure_class=BulkFailureClass.PROVIDER_EXHAUSTED,
            )
            if changed:
                result.failed += 1
            return
        delay = timedelta(seconds=_RETRY_BACKOFF_BASE_SECONDS * 2 ** (attempts - 1))
        changed = await bulk_store.postpone_item(
            connection,
            item_id=item.id,
            from_state=item.state,
            next_attempt_at=self._clock() + delay,
            count_attempt=True,
        )
        if changed:
            result.retry_scheduled += 1

    async def _finish_idle_bulks(self, lock_connection: AsyncConnection, result: DrainTurnResult) -> None:
        for bulk_id in await bulk_store.list_idle_active_bulk_ids(lock_connection):
            try:
                async with self._engine.begin() as connection:
                    if await bulk_store.mark_bulk_finished(connection, bulk_id=bulk_id):
                        result.bulks_finished += 1
            except Exception:
                logger.exception("El drenador no pudo cerrar un lote (bulk_id=%s)", bulk_id)
                result.errors += 1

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
        *,
        resolution_id: uuid.UUID | None = None,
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
                resolution_id=resolution_id,
            )


def _needs_provider(item: BulkItemSnapshot) -> bool:
    """`deferred(identity)` con pista, o una externa aún sin pista: lo demás solo
    espera admisión.
    """
    return item.state is BulkItemState.DEFERRED and (
        item.track_id is None or item.deferred_reason is BulkDeferredReason.IDENTITY
    )


def _user_start_order(candidate: DrainCandidate) -> tuple[datetime, int]:
    """Solo fija en que orden entran los usuarios al reparto (equidad entre
    usuarios, sin cambios); el orden dentro de cada usuario es otro.
    """
    return (candidate.bulk_created_at, candidate.item.position)


def _in_admission_order(candidates: list[DrainCandidate]) -> list[DrainCandidate]:
    """Orden de ADR-0028 5.2/5.3 para las diferidas, el mismo del `#n` de
    Downloads: `(position, lote mas reciente, bulk.id, item.created_at, item.id)`.
    Asi el numero que ve el usuario es el orden real de admision. Ordena en
    pasadas estables de la clave menos a la mas significativa porque la fecha
    del lote va descendente.
    """
    ordered = sorted(candidates, key=lambda c: (c.item.created_at, c.item.id))
    ordered.sort(key=lambda c: c.item.bulk_id)
    ordered.sort(key=lambda c: c.bulk_created_at, reverse=True)
    # Estable: `reverse=True` conserva el orden relativo de los empates, asi
    # que bulk.id sigue ascendente dentro de una misma fecha.
    ordered.sort(key=lambda c: c.item.position)
    return ordered


def _count_admission(result: DrainTurnResult, state: BulkItemState) -> None:
    if state is BulkItemState.ACTIVE:
        result.admitted += 1
    elif state is BulkItemState.FAILED:
        result.failed += 1
    elif state is BulkItemState.NEEDS_PICK:
        result.needs_pick += 1
    else:
        result.still_deferred += 1
