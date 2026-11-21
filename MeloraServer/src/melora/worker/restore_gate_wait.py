"""El worker no trabaja con la compuerta de restauración cerrada (ADR-0010 3.3.2).

El worker nunca reconcilia: sólo espera a que `api` abra la compuerta. Con ella cerrada no
reclama jobs, no ejecuta el scheduler, no escribe en `/data/media` y no llama a proveedores;
simplemente no ha construido nada de eso todavía. Late con estado `gated` y reevalúa.

Backoff de 5 a 30 s (decisión del owner-orquestador, 2026-11-21): con la compuerta cerrada
`api` tampoco sirve, así que el usuario no ve un worker lento, no ve nada; reaccionar pronto a
la apertura importa más que ahorrar una consulta cada 30 s.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.restore_gate import RestoreGateResult, evaluate_worker_restore_gate

logger = logging.getLogger(__name__)

GATED_BACKOFF_INITIAL_SECONDS = 5.0
GATED_BACKOFF_MAX_SECONDS = 30.0

_BACKOFF_GROWTH_FACTOR = 2


async def _evaluate(engine: AsyncEngine, instance_directory: Path) -> RestoreGateResult:
    async with engine.connect() as connection:
        result = await evaluate_worker_restore_gate(connection, instance_directory=instance_directory)
        await connection.rollback()
    return result


async def wait_for_open_restore_gate(
    engine: AsyncEngine,
    stop_event: asyncio.Event,
    *,
    instance_directory: Path,
    initial_backoff_seconds: float = GATED_BACKOFF_INITIAL_SECONDS,
    max_backoff_seconds: float = GATED_BACKOFF_MAX_SECONDS,
    evaluate: Callable[[AsyncEngine, Path], Awaitable[RestoreGateResult]] = _evaluate,
) -> bool:
    """Devuelve `True` cuando la compuerta está abierta, o `False` si se pidió apagar antes.

    La espera es la de `stop_event`, no un `sleep`: una señal saca al worker del backoff al
    instante. Si la evaluación falla (base caída, diario ilegible) se trata como cerrada y se
    reintenta: un worker que no sabe si la compuerta está abierta no trabaja.
    """
    backoff = initial_backoff_seconds
    while not stop_event.is_set():
        try:
            result = await evaluate(engine, instance_directory)
        except Exception as error:
            logger.error("heartbeat: gated (no se pudo evaluar la compuerta: %s)", type(error).__name__)
        else:
            if result.is_open:
                return True
            signals = ", ".join(signal.value for signal in result.signals)
            logger.info("heartbeat: gated (compuerta de restauracion cerrada; senales: %s)", signals)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=backoff)
        except TimeoutError:
            pass
        backoff = min(backoff * _BACKOFF_GROWTH_FACTOR, max_backoff_seconds)
    return False
