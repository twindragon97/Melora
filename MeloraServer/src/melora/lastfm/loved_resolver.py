"""Orquestador que resuelve un loved de Last.fm.

El runner de turnos es quien lo llama. Aquí no hay advisory lock ni cesión de
turno por ítem sin reserva. El ítem sólo se escribe con `LovedItemStore.settle`, en un único punto.
Sin datos del usuario en los logs: sólo `case_id` y nombres de tipo.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.loved_case_store import LovedCaseStore, OpenedCase
from melora.lastfm.loved_free_stages import LovedFreeStages
from melora.lastfm.loved_item_store import LovedItem, LovedItemStore
from melora.lastfm.loved_outcome import LovedOutcome, LovedOutcomeKind, translate_queued
from melora.matching.models import ResolutionState
from melora.matching.service import QueuedOutcome
from melora.media.artwork_store import ArtworkStore
from melora.personalization.candidate_memory import Seconds, Unqueried, settle_unfetchable
from melora.personalization.duration_access import DurationProviders
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.graph_provider_access import LASTFM
from melora.personalization.ytm_budget_store import PostgresYtmBudgetStore, ReserveStatus
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

#: Cuánto se espera a que el calentador de duraciones pregunte a Last.fm antes de volver a mirar.
LOVED_DURATION_WAIT = timedelta(minutes=5)
#: Pasado este tiempo esperando, se resuelve sin duración.
LOVED_DURATION_WAIT_LIMIT = timedelta(hours=24)
#: Reintento tras un `QUEUED` por carrera: el primer escalón del backoff.
LOVED_QUEUED_RETRY = timedelta(seconds=60)

_SUCCESS_STATES = (
    ResolutionState.RESOLVED_AUTO,
    ResolutionState.NEEDS_CHOICE,
    ResolutionState.NO_CANDIDATES,
)


@dataclass(frozen=True, slots=True)
class ResolveResult:
    outcome: LovedOutcome
    settled: bool


class LovedResolver:
    def __init__(
        self,
        *,
        item_store: LovedItemStore,
        free_stages: LovedFreeStages,
        case_store: LovedCaseStore,
        memory_store: PostgresCandidateMemoryStore,
        budget_store: PostgresYtmBudgetStore,
        resolution_service,
        artwork_store: ArtworkStore | None,
        resolve_timeout_seconds: float,
        duration_providers: Callable[[], Awaitable[DurationProviders]],
    ) -> None:
        self._duration_providers = duration_providers
        self._item_store = item_store
        self._free_stages = free_stages
        self._case_store = case_store
        self._memory_store = memory_store
        self._budget_store = budget_store
        self._resolution_service = resolution_service
        self._artwork_store = artwork_store
        self._resolve_timeout_seconds = resolve_timeout_seconds

    async def resolve(self, item: LovedItem, *, now: datetime, jitter: float) -> ResolveResult:
        """Resuelve un loved y asienta el resultado. `DatabaseUnavailableError` se propaga sin asentar.

        `settled` es lo que devolvió `LovedItemStore.settle`: False si el ítem ya no estaba como se leyó.
        """
        outcome = await self._decide(item, now=now, jitter=jitter)
        settled = await self._item_store.settle(item, outcome, now=now, jitter=jitter)
        return ResolveResult(outcome=outcome, settled=settled)

    async def _decide(self, item: LovedItem, *, now: datetime, jitter: float) -> LovedOutcome:
        open_case = await self._case_store.find_open_case(item)

        hit = await self._free_stages.find(item)
        if hit is not None:
            if open_case is not None:
                if hit.via == "mapping":
                    expired = await self._case_store.expire_with_mapping(item, open_case.case_id, hit)
                else:
                    expired = await self._case_store.expire_own_case(item, open_case.case_id)
                if not expired:
                    # El usuario eligió entre la lectura y el cierre: manda su elección, no el acierto.
                    picked = await self._case_store.closed_case_pick(item, open_case.case_id)
                    if picked is not None:
                        return LovedOutcome(
                            LovedOutcomeKind.RESOLVED,
                            track_id=picked,
                            resolution_id=open_case.case_id,
                            own_case=True,
                        )
            return LovedOutcome(LovedOutcomeKind.RESOLVED, track_id=hit.track_id, own_case=False)

        if open_case is not None and open_case.state == ResolutionState.NEEDS_CHOICE.value:
            return LovedOutcome(LovedOutcomeKind.NEEDS_PICK, resolution_id=open_case.case_id)

        duration_s, waiting = await self._duration(item, now)
        if waiting:
            return LovedOutcome(
                LovedOutcomeKind.WAIT, until=now + LOVED_DURATION_WAIT, awaiting_duration=True
            )

        # Renovar antes sellaría demanda sin reservar y bloquearía los mixes 2 min.
        await self._budget_store.renew_loved_demand(item.resolution_class)
        reservation = await self._budget_store.try_reserve(klass=item.resolution_class)
        if reservation.status is ReserveStatus.SPACING:
            return LovedOutcome(LovedOutcomeKind.SPACING, wait_seconds=reservation.wait_seconds)
        if not reservation.granted:
            return LovedOutcome(LovedOutcomeKind.NO_BUDGET)

        opened = await self._case_store.open_case(item, duration_s=duration_s)
        if opened is None:
            return LovedOutcome(LovedOutcomeKind.WAIT)

        return await self._resolve_case(opened, now, jitter)

    async def _duration(self, item: LovedItem, now: datetime) -> tuple[int | None, bool]:
        """(duración, esperar). Una versión vieja del normalizador no tiene memoria fiable."""
        if item.normalizer_version != NORMALIZER_VERSION:
            return None, False
        key = (item.artist_key, item.title_key)
        # Un loved lo aportó Last.fm; si ese proveedor no está legible, vale el de otro que sí lo esté.
        providers = await self._duration_providers()
        states = await self._memory_store.durations(
            [key], readable=providers.readable, preferred={key: LASTFM}
        )
        # Sin proveedor al que pedir duraciones, un `Unqueried` no cambiará: esperar sería para nada.
        state = settle_unfetchable(states, fetchable=providers.fetchable)[key]
        if isinstance(state, Seconds):
            return state.value, False
        if isinstance(state, Unqueried) and (
            item.awaiting_duration_since is None
            or now - item.awaiting_duration_since < LOVED_DURATION_WAIT_LIMIT
        ):
            return None, True
        return None, False

    async def _resolve_case(self, opened: OpenedCase, now: datetime, jitter: float) -> LovedOutcome:
        try:
            queued = await asyncio.wait_for(
                self._resolution_service.resolve_queued(
                    opened.case_id,
                    cap=0,
                    artwork_store=self._artwork_store,
                    system_actor=True,
                ),
                timeout=self._resolve_timeout_seconds,
            )
        except DatabaseUnavailableError:
            raise
        except Exception as error:  # noqa: BLE001 - cualquier fallo del proveedor es transitorio
            logger.info("loved: fallo al resolver (%s) caso %s", type(error).__name__, opened.case_id)
            return LovedOutcome(LovedOutcomeKind.TRANSIENT)

        await self._update_breaker(queued, jitter)
        outcome = translate_queued(queued, opened.case_id)
        if outcome.kind is LovedOutcomeKind.WAIT and outcome.until is None:
            # Un WAIT sin fecha no se asienta: el ítem quedaría sin `not_before` y gastaría una ficha
            # por turno.
            return replace(outcome, until=now + LOVED_QUEUED_RETRY)
        return outcome

    async def _update_breaker(self, queued: QueuedOutcome, jitter: float) -> None:
        if queued.rate_limited:
            await self._budget_store.record_rate_limited(jitter)
        elif queued.state in _SUCCESS_STATES and not queued.reused:
            # Un expediente reutilizado no llamó a YouTube Music: no dice nada de su salud.
            await self._budget_store.record_success()
