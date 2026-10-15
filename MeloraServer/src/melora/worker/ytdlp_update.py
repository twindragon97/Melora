"""Programación de la pasada del actualizador de yt-dlp en el worker.

ADR-0010 §4.2 punto 3: primera pasada al arrancar y luego cada 24 h, con un
solo instalador aunque haya varias réplicas (advisory lock de sesión, clase 6).

Corre como tarea aparte dentro del `gather` de `worker.main.run`, no dentro de
`run_idle_loop`: una pasada dura minutos (pip, PyPI) y dentro del bucle de
latido retrasaría el latido y la purga.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.acquisition.ytdlp_update_pass import run_update_pass
from melora.audit.entry import AuditEntry
from melora.audit.store import record
from melora.data.advisory_lock import try_hold_ytdlp_updater_lock

logger = logging.getLogger(__name__)

YTDLP_UPDATE_INTERVAL_SECONDS = 24 * 60 * 60

LockAttempt = Callable[[], AbstractAsyncContextManager[bool]]


async def record_audit_in_own_transaction(engine: AsyncEngine, entry: AuditEntry) -> None:
    async with engine.begin() as connection:
        await record(connection, entry)


async def run_pass_if_sole_installer(
    try_lock: LockAttempt, run_pass: Callable[[], Awaitable[object]]
) -> None:
    """Corre la pasada solo si esta réplica obtiene el lock; lo suelta siempre."""
    async with try_lock() as acquired:
        if not acquired:
            logger.info("ytdlp.update_pass skipped: another replica holds the installer lock")
            return
        await run_pass()


def make_update_pass(engine: AsyncEngine) -> Callable[[], Awaitable[None]]:
    """La pasada real del worker: bajo el lock, auditando con su propia transacción."""
    return functools.partial(
        run_pass_if_sole_installer,
        functools.partial(try_hold_ytdlp_updater_lock, engine),
        functools.partial(
            run_update_pass,
            record_audit=functools.partial(record_audit_in_own_transaction, engine),
        ),
    )


async def run_update_loop(
    stop_event: asyncio.Event,
    *,
    interval_seconds: float,
    update_pass: Callable[[], Awaitable[object]],
) -> None:
    """Pasada inmediata y luego una cada `interval_seconds` (contados desde que
    termina la anterior) hasta `stop_event`.

    Si el apagado llega con una pasada en curso NO se cancela: se espera a que
    termine. La pasada corre bajo el advisory lock y su hilo bloqueante (pip hasta
    300 s, humo 90 s, `switch_to`) no se puede cancelar; soltar el lock antes
    dejaría a otra réplica borrar o instalar sobre lo que ese hilo aún escribe.
    El contenedor tiene su propio plazo de parada y, si lo mata, PostgreSQL suelta
    el lock con la conexión.
    """
    while not stop_event.is_set():
        pass_task = asyncio.ensure_future(update_pass())
        stop_task = asyncio.ensure_future(stop_event.wait())
        try:
            await asyncio.wait({pass_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
            if not pass_task.done():
                logger.info("ytdlp.update_pass shutdown requested: waiting for the pass to finish")
                await asyncio.wait({pass_task})
        except asyncio.CancelledError:
            # Misma razón que el apagado: cancelar el bucle con la pasada viva
            # soltaría el lock mientras pip aún escribe. Se espera a la pasada
            # y luego se re-lanza la cancelación.
            if not pass_task.done():
                logger.info("ytdlp.update_pass cancelled: waiting for the pass to finish")
                with contextlib.suppress(Exception):
                    await asyncio.shield(pass_task)
            raise
        finally:
            stop_task.cancel()
            await asyncio.gather(stop_task, return_exceptions=True)
        if pass_task.done() and not pass_task.cancelled() and pass_task.exception() is not None:
            logger.error(
                "ytdlp.update_pass crashed: %s", type(pass_task.exception()).__name__
            )
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
