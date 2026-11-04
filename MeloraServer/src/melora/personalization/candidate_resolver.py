"""Resolver un candidato de mix contra YouTube Music (M23b S9d, spec m23b §4 pasos 4 a 6).

Una función, un candidato con duración. El bucle de turnos, la selección y la publicación son de
otras piezas. Imita `matching/service.py:resolve_queued` (M20): `rank_candidates` -> `decide` ->
`get_song_details` -> `plan_materialization` -> `prepare_materialization_plan` (red, fuera de
transacción) -> una transacción que materializa **y** escribe la memoria `resolved`.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.materialization import (
    IncompleteVideoDetailsError,
    MissingDurationError,
    NotOfficialVideoError,
    VideoNotAudioError,
    plan_materialization,
)
from melora.catalog.search_result_materialization import (
    materialize_planned_in_background,
    prepare_materialization_plan,
)
from melora.matching.models import MatchTarget, ResolutionState
from melora.matching.resolver import Ranking, decide, rank_candidates
from melora.matching.settings import MatchingSettings
from melora.media.artwork_store import ArtworkStore
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.profile import TrackKey
from melora.personalization.ytm_budget_store import PostgresYtmBudgetStore, ReserveStatus, ResolutionClass
from melora.providers.catalog import MusicCatalogProvider
from melora.providers.errors import ProviderError, RateLimited

logger = logging.getLogger(__name__)

#: Vídeos que `plan_materialization` rechaza (D-153): no valen para el catálogo.
_MATERIALIZATION_REJECTIONS = (
    NotOfficialVideoError,
    VideoNotAudioError,
    MissingDurationError,
    IncompleteVideoDetailsError,
)


class CandidateOutcomeKind(StrEnum):
    RESOLVED = "resolved"
    REJECTED = "rejected"
    NO_MATCH = "no_match"
    TRANSIENT = "transient"
    RATE_LIMITED = "rate_limited"
    NO_BUDGET = "no_budget"
    #: No se llamó al proveedor: falta el espaciado mínimo entre reservas. Quien llama espera y reintenta.
    SPACING = "spacing"


@dataclass(frozen=True, slots=True)
class MixCandidate:
    """Los nombres vienen de la caché de Last.fm; `duration_s` es > 0."""

    key: TrackKey
    artist_name: str
    title: str
    duration_s: int


@dataclass(frozen=True, slots=True)
class CandidateOutcome:
    kind: CandidateOutcomeKind
    track_id: uuid.UUID | None = None
    #: Sólo con `SPACING`.
    wait_seconds: float = 0.0


async def resolve_candidate(
    candidate: MixCandidate,
    *,
    engine: AsyncEngine,
    provider: MusicCatalogProvider,
    settings: MatchingSettings,
    budget_store: PostgresYtmBudgetStore,
    memory_store: PostgresCandidateMemoryStore,
    artwork_store: ArtworkStore | None,
    jitter_fraction: float,
) -> CandidateOutcome:
    """Resuelve un candidato. Tabla del paso 6:

    - metadatos insuficientes: memoria `rejected` antes de reservar (H9);
    - reserva denegada (sin ficha, disyuntor): `NO_BUDGET`, sin red ni memoria;
    - reserva retenida sólo por el espaciado: `SPACING` con los segundos que faltan, sin red ni memoria;
    - confianza alta: materializa (actor de sistema) y escribe `resolved` en **la misma
      transacción: `RESOLVED` con `track_id`;
    - media o baja (cualquier otro estado con ranking, o metadatos insuficientes): sin catálogo,
      memoria `rejected`;
    - rechazo de `plan_materialization` (D-153): memoria `rejected`;
    - `NO_CANDIDATES`: memoria `no_match`;
    - `TRANSIENT_FAILURE` que no es `RateLimited`, o `ProviderError` en detalles o plan:
      sin memoria, `TRANSIENT`;
    - `RateLimited` (del comparador o relanzado por `prepare_materialization_plan`):
      `record_rate_limited(jitter)` y `RATE_LIMITED`; quien llama acaba el turno.

    Racha del disyuntor: `record_success()` se llama cuando las llamadas a YouTube Music
    terminan sin `RateLimited`, o sea en `RESOLVED`, `rejected` y `no_match`. Un `TRANSIENT`
    de otro tipo no pone la racha a cero.

    Sin nombres en los logs.
    """
    target = MatchTarget(
        title=candidate.title, artists=(candidate.artist_name,), duration_s=candidate.duration_s
    )
    if not target.has_enough_metadata:
        # Sin llamada al proveedor no hay nada que cobrar ni racha que tocar.
        await memory_store.remember_rejected(candidate.key)
        return CandidateOutcome(CandidateOutcomeKind.REJECTED)

    reservation = await budget_store.try_reserve(klass=ResolutionClass.MIX)
    if reservation.status is ReserveStatus.SPACING:
        return CandidateOutcome(CandidateOutcomeKind.SPACING, wait_seconds=reservation.wait_seconds)
    if not reservation.granted:
        return CandidateOutcome(CandidateOutcomeKind.NO_BUDGET)

    outcome = await rank_candidates(target, provider, settings)

    if not isinstance(outcome, Ranking):
        if outcome.state is ResolutionState.TRANSIENT_FAILURE:
            if outcome.failure_kind == RateLimited.__name__:
                return await _rate_limited(budget_store, jitter_fraction)
            return CandidateOutcome(CandidateOutcomeKind.TRANSIENT)
        if outcome.state is ResolutionState.NO_CANDIDATES:
            await memory_store.remember_no_match(candidate.key)
            await budget_store.record_success()
            return CandidateOutcome(CandidateOutcomeKind.NO_MATCH)
        return await _rejected(candidate, memory_store, budget_store)

    resolution = decide(outcome, settings)
    if resolution.state is not ResolutionState.RESOLVED_AUTO:
        logger.info("mix: candidato sin confianza alta, no entra en el catálogo")
        return await _rejected(candidate, memory_store, budget_store)

    assert resolution.chosen is not None
    try:
        details = await provider.get_song_details(resolution.chosen.candidate.video_id)
        plan_materialization(details)
        plan = await prepare_materialization_plan(
            engine, provider, details, artwork_store=artwork_store
        )
    except _MATERIALIZATION_REJECTIONS:
        return await _rejected(candidate, memory_store, budget_store)
    except RateLimited:
        return await _rate_limited(budget_store, jitter_fraction)
    except ProviderError as exc:
        # El tipo del fallo, nunca su mensaje.
        logger.info("mix: fallo transitorio del proveedor (%s)", type(exc).__name__)
        return CandidateOutcome(CandidateOutcomeKind.TRANSIENT)

    async with engine.begin() as connection:
        materialized = await materialize_planned_in_background(connection, plan)
        await memory_store.remember_resolved_on(connection, candidate.key, materialized.track_id)
    await budget_store.record_success()
    return CandidateOutcome(CandidateOutcomeKind.RESOLVED, materialized.track_id)


async def _rate_limited(
    budget_store: PostgresYtmBudgetStore, jitter_fraction: float
) -> CandidateOutcome:
    await budget_store.record_rate_limited(jitter_fraction)
    return CandidateOutcome(CandidateOutcomeKind.RATE_LIMITED)


async def _rejected(
    candidate: MixCandidate,
    memory_store: PostgresCandidateMemoryStore,
    budget_store: PostgresYtmBudgetStore,
) -> CandidateOutcome:
    await memory_store.remember_rejected(candidate.key)
    await budget_store.record_success()
    return CandidateOutcome(CandidateOutcomeKind.REJECTED)
