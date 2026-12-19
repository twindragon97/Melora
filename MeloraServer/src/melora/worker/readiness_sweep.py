"""Barrido de readiness para todos los usuarios, vinculen Last.fm o no.

El lector de señales de Last.fm sólo conoce a quien tiene vínculo. Este bucle crea la fila de `personalization_readiness`
de quien no la tiene y evalúa a quien la tiene vencida, para que un usuario que nunca vinculó (o se desvinculó) también
llegue a tener mixes con su historial propio. Evaluar a alguien ya evaluado por el lector es inocuo: el evaluador toma
los mismos cerrojos y sólo escribe si `next_eval_at` venció.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.readiness_store import PostgresReadinessEvaluator

logger = logging.getLogger(__name__)

READINESS_SWEEP_INTERVAL_SECONDS = 60.0
#: Evaluaciones por pasada; si se llena, la siguiente pasada sale sin esperar.
READINESS_SWEEP_BATCH = 20

# Mismos valores iniciales que la fila que crea el lector de señales al vincular.
_ENSURE_ROWS = text(
    "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, dimensions, "
    "next_eval_at) SELECT app_user.id, 'insufficient', 'insufficient', 'insufficient_signals', "
    "CAST('{}' AS jsonb), :now FROM app_user WHERE NOT EXISTS "
    "(SELECT 1 FROM personalization_readiness WHERE user_id = app_user.id) "
    "ON CONFLICT (user_id) DO NOTHING"
)
_DUE_USERS = text(
    "SELECT user_id FROM personalization_readiness WHERE next_eval_at <= :now ORDER BY next_eval_at, user_id LIMIT :batch"
)


class ReadinessSweep:
    def __init__(
        self,
        engine: AsyncEngine,
        evaluator: PostgresReadinessEvaluator,
        *,
        batch: int = READINESS_SWEEP_BATCH,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._evaluator = evaluator
        self._batch = batch
        self._clock = clock

    async def run_pass(self) -> bool:
        """Crea las filas que faltan y evalúa un lote de vencidas. `True` si el lote se llenó."""
        now = self._clock()
        async with self._engine.begin() as connection:
            await connection.execute(_ENSURE_ROWS, {"now": now})
            due: list[UUID] = [
                row[0] for row in await connection.execute(_DUE_USERS, {"now": now, "batch": self._batch})
            ]
        for user_id in due:
            try:
                await self._evaluator.evaluate_if_due(user_id, now)
            except Exception as error:  # noqa: BLE001 - un usuario roto no deja sin evaluar al resto
                logger.error("readiness.sweep_failed user=%s (%s)", user_id, type(error).__name__)
        return len(due) >= self._batch


async def run_readiness_sweep_loop(
    stop_event: asyncio.Event,
    *,
    run_pass: Callable[[], Awaitable[bool]],
    interval_seconds: float = READINESS_SWEEP_INTERVAL_SECONDS,
) -> None:
    """Pasadas seguidas mientras el lote salga lleno; si no, una cada `interval_seconds`."""
    while not stop_event.is_set():
        batch_was_full = False
        try:
            batch_was_full = await run_pass()
        except Exception as error:  # noqa: BLE001 - una pasada rota no tumba el bucle
            logger.error("readiness.sweep_pass_failed (%s)", type(error).__name__)
        if not batch_was_full:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
