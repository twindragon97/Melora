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
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.readiness_store import PostgresReadinessEvaluator
from melora.personalization.account_gone import is_account_gone
from melora.platform.errors import PersonalizationLockTimeoutError

logger = logging.getLogger(__name__)

READINESS_SWEEP_INTERVAL_SECONDS = 60.0
#: Evaluaciones por pasada; si se llena, la siguiente pasada sale sin esperar.
READINESS_SWEEP_BATCH = 20
#: Cuánto se aplaza a un usuario cuya evaluación lanza, para que no monopolice las pasadas.
FAILURE_BACKOFF = timedelta(minutes=30)
#: Mínimo entre dos evaluaciones de quien aún no tiene mixes y escucha música.
LISTEN_REEVAL_FLOOR = timedelta(minutes=15)

# Mismos valores iniciales que la fila que crea el lector de señales al vincular.
_ENSURE_ROWS = text(
    "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, dimensions, "
    "next_eval_at) SELECT app_user.id, 'insufficient', 'insufficient', 'insufficient_signals', "
    "CAST('{}' AS jsonb), :now FROM app_user WHERE NOT EXISTS "
    "(SELECT 1 FROM personalization_readiness WHERE user_id = app_user.id) "
    "ON CONFLICT (user_id) DO NOTHING"
)
# `insufficient` y `warming`: quien está calentando también espera mixes, y sin adelanto tardaría horas en pasar
# a `ready`. Un `warming` baja de estado por histéresis (varias evaluaciones seguidas bajo el umbral), y adelantar
# sus evaluaciones convertiría esa espera de horas en minutos; por eso no se adelanta si ya lleva alguna evaluación
# bajo el umbral (`below_threshold_evals > 0`). Con `next_eval_at` más allá de `:horizon` (ahora + aplazo por fallo)
# se respeta tanto el aplazo tras un fallo como el siguiente plazo normal de 15 minutos. Sin historial activo no hay
# nada que adelantar. Se mira `started_at` (hora del cliente, acotada por la API) porque el rol del worker sólo
# puede leer `user_id`, `track_id` y `started_at` de `listen`; una escucha sincronizada tarde, con `started_at`
# anterior a la evaluación, no adelanta y espera su plazo normal.
_BRING_FORWARD_ON_NEW_LISTEN = text(
    "UPDATE personalization_readiness AS r SET next_eval_at = :now "
    "WHERE r.engine_state IN ('insufficient', 'warming') AND r.below_threshold_evals = 0 "
    "AND r.evaluated_at IS NOT NULL "
    "AND r.evaluated_at <= :reeval_floor AND r.next_eval_at > :horizon "
    "AND COALESCE((SELECT s.use_listening_history FROM personalization_settings s WHERE s.user_id = r.user_id), true) "
    "AND EXISTS (SELECT 1 FROM listen l WHERE l.user_id = r.user_id AND l.started_at > r.evaluated_at)"
)
_DEFER_USER = text("UPDATE personalization_readiness SET next_eval_at = :later WHERE user_id = :user_id")
_DUE_USERS = text(
    "SELECT user_id FROM personalization_readiness WHERE next_eval_at <= :now ORDER BY next_eval_at, user_id LIMIT :batch"
)


_DEADLOCK_DETECTED_SQLSTATE = "40P01"


def _sqlstate(error: DBAPIError) -> str:
    return str(getattr(error.orig, "sqlstate", "") or "").upper()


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
        """Crea las filas que faltan y evalúa un lote de vencidas. `True` si el lote venía lleno y evaluó a alguien."""
        now = self._clock()
        await self._ensure_rows(now)
        await self._bring_forward_listeners(now)
        async with self._engine.begin() as connection:
            due: list[UUID] = [
                row[0] for row in await connection.execute(_DUE_USERS, {"now": now, "batch": self._batch})
            ]
        evaluated = 0
        for user_id in due:
            try:
                await self._evaluator.evaluate_if_due(user_id, now)
                evaluated += 1
            except PersonalizationLockTimeoutError:
                # Cerrojo ocupado por otra operación del usuario: no es un fallo suyo. Sin aplazo, así no se pisa el
                # «evaluar ya» de quien lo adelantó; la pasada siguiente (60 s) lo reintenta.
                logger.warning("readiness.sweep_lock_busy user=%s", user_id)
            except DBAPIError as error:
                if _sqlstate(error) != _DEADLOCK_DETECTED_SQLSTATE:
                    logger.error("readiness.sweep_failed user=%s (%s)", user_id, type(error).__name__)
                    await self._defer_failed(user_id, now)
                    continue
                # Interbloqueo detectado con otra transacción: contención pasajera, como el cerrojo ocupado.
                logger.warning("readiness.sweep_deadlock user=%s", user_id)
            except Exception as error:  # noqa: BLE001 - un usuario roto no deja sin evaluar al resto
                logger.error("readiness.sweep_failed user=%s (%s)", user_id, type(error).__name__)
                await self._defer_failed(user_id, now)
        # Lote lleno = había un lote entero de vencidos y al menos uno se evaluó: los que quedan detrás siguen en
        # cabeza y no hay que esperar 60 s por un usuario con el cerrojo ocupado. Si ninguno se evalúa (todos fallan
        # o están ocupados) no se repite: giraría en caliente sobre los mismos usuarios.
        return len(due) >= self._batch and evaluated > 0

    async def _ensure_rows(self, now: datetime) -> None:
        """En su propia transacción: una cuenta borrada a mitad de la inserción no tumba la pasada."""
        try:
            async with self._engine.begin() as connection:
                await connection.execute(_ENSURE_ROWS, {"now": now})
        except IntegrityError as error:
            if not is_account_gone(error):
                raise
            logger.warning("readiness.sweep_account_gone")

    async def _bring_forward_listeners(self, now: datetime) -> None:
        """Una escucha nueva adelanta la evaluación de quien aún no tiene mixes (`insufficient` o `warming`).

        Sin adelanto esperaría horas. No adelanta a quien tiene una bajada de estado a medias, para no acelerarla.
        Sólo mueve un plazo hacia atrás, así que no toma cerrojos: el evaluador toma los suyos.
        """
        async with self._engine.begin() as connection:
            await connection.execute(
                _BRING_FORWARD_ON_NEW_LISTEN,
                {"now": now, "reeval_floor": now - LISTEN_REEVAL_FLOOR, "horizon": now + FAILURE_BACKOFF},
            )

    async def _defer_failed(self, user_id: UUID, now: datetime) -> None:
        """Aplaza al usuario que falla para que no vuelva el primero en cada pasada."""
        try:
            async with self._engine.begin() as connection:
                # Si la fila ya no existe (cuenta borrada) el UPDATE no toca nada, y está bien.
                await connection.execute(_DEFER_USER, {"user_id": user_id, "later": now + FAILURE_BACKOFF})
        except Exception as error:  # noqa: BLE001 - aplazar es de mejor esfuerzo; la pasada sigue
            logger.error("readiness.sweep_defer_failed user=%s (%s)", user_id, type(error).__name__)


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
