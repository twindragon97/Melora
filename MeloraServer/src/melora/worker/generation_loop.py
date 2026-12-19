"""Bucle del worker que genera los mixes.

Un solo bucle por worker y secuencial: un turno cada vez. Cada ronda empieza con un barrido barato
(da demanda inicial a quien ya era `ready` y no tiene fila, y promueve las regeneraciones vencidas) y encadena turnos
mientras `run_once()` devuelva `True`; cuando devuelve `False` duerme `GENERATION_IDLE_SECONDS` y vuelve a empezar.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import random
from collections.abc import Awaitable, Callable
from functools import cache

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.tag_cache_store import PostgresTagCacheStore
from melora.media.artwork_store import ArtworkStore
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.candidate_resolver import resolve_candidate
from melora.personalization.graph_demand_store import PostgresGraphDemandStore
from melora.personalization.generation_snapshot_store import PostgresGenerationSnapshotStore
from melora.personalization.generation_state_store import PostgresGenerationStateStore
from melora.personalization.generation_turn import GenerationTurnRunner
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from melora.personalization.recommendation_store import PostgresRecommendationStore
from melora.personalization.profile_store import PostgresProfileStore
from melora.personalization.ytm_budget_store import PostgresYtmBudgetStore
from melora.platform.config import load_lastfm_credentials, load_matching_settings
from melora.providers.factory import build_catalog_provider
from melora.providers.lazy import LazyCatalogProvider
from melora.worker.scrobble_sender import _wait_or_stop

logger = logging.getLogger(__name__)

#: Pausa cuando no hay nadie a quien le toque turno.
GENERATION_IDLE_SECONDS = 30.0


def build_generation_loop_parts(
    engine: AsyncEngine,
) -> tuple[GenerationTurnRunner, PostgresGenerationStateStore]:
    """El runner de turnos y el almacén de estado, que el bucle usa también para el barrido.

    El proveedor de YouTube Music es perezoso y memoizado, como en `api`: el worker arranca aunque falte
    `ytmusicapi` y el fallo sale en el primer turno que lo necesite.
    """
    state_store = PostgresGenerationStateStore(engine)
    memory_store = PostgresCandidateMemoryStore(engine)
    resolve = functools.partial(
        resolve_candidate,
        engine=engine,
        provider=LazyCatalogProvider(cache(build_catalog_provider)),
        settings=load_matching_settings(),
        budget_store=PostgresYtmBudgetStore(engine),
        memory_store=memory_store,
        artwork_store=ArtworkStore(engine),
    )
    runner = GenerationTurnRunner(
        state_store=state_store,
        profile_store=PostgresProfileStore(engine),
        snapshot_store=PostgresGenerationSnapshotStore(
            engine, lastfm_key_configured=load_lastfm_credentials() is not None
        ),
        memory_store=memory_store,
        publisher=PostgresMixPublisherStore(engine),
        resolve=resolve,
        jitter=random.random,
        tag_store=PostgresTagCacheStore(engine),
        recommendation_store=PostgresRecommendationStore(engine),
        graph_demand_store=PostgresGraphDemandStore(engine),
    )
    return runner, state_store


async def run_generation_loop(
    stop_event: asyncio.Event,
    *,
    run_turn: Callable[[], Awaitable[bool]],
    bootstrap: Callable[[], Awaitable[int]],
    promote: Callable[[], Awaitable[int]],
    idle_seconds: float = GENERATION_IDLE_SECONDS,
    pause: Callable[[asyncio.Event, float], Awaitable[None]] = _wait_or_stop,
) -> None:
    """Barrido y turnos seguidos hasta que no queda nadie; entonces `idle_seconds` de pausa."""
    while not stop_event.is_set():
        await _sweep(bootstrap, promote)
        while not stop_event.is_set():
            try:
                did_turn = await run_turn()
            # Sólo el tipo, sin traza: el turno maneja nombres de artista y pista, y los mensajes de la base y
            # del proveedor pueden incluirlos (parámetros de SQL, texto de búsqueda), así que no se puede garantizar.
            except Exception as error:  # noqa: BLE001 - un turno roto no tumba el bucle
                logger.error("generation.turn_failed (%s)", type(error).__name__)
                break
            if not did_turn:
                break
        await pause(stop_event, idle_seconds)


async def _sweep(bootstrap: Callable[[], Awaitable[int]], promote: Callable[[], Awaitable[int]]) -> None:
    for name, step in (("bootstrap", bootstrap), ("promote", promote)):
        try:
            changed = await step()
        except Exception as error:  # noqa: BLE001 - el barrido se repite en la ronda siguiente
            logger.error("generation.%s_failed (%s)", name, type(error).__name__)
            continue
        if changed:
            logger.info("generation.%s users=%d", name, changed)
