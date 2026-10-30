"""Bucle del worker que purga el outbox de scrobbling (M22 S7, spec m22 DM-21).

Cada pasada lleva a `dropped` lo que salió de la ventana y borra las lápidas que superaron la
retención, por lotes de 500 hasta que un lote sale incompleto. Idempotente: repetirla no cambia
nada. Logs: sólo recuentos por estado; nunca nombres.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import timedelta

from melora.lastfm.love_queue_store import LoveQueueStore
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore

logger = logging.getLogger(__name__)

PURGE_BATCH_SIZE = 500
PURGE_INTERVAL_SECONDS = 60.0
KEEP_ACCEPTED_PER_USER = 3


class ScrobblePurger:
    def __init__(
        self,
        store: ScrobbleOutboxStore,
        *,
        window: timedelta,
        retention: timedelta,
        love_store: LoveQueueStore | None = None,
    ) -> None:
        self._store = store
        self._window = window
        self._retention = retention
        self._love_store = love_store

    async def run_pass(self) -> bool:
        """Una pasada completa. Devuelve `True` si cambió alguna fila."""
        changed = False
        if self._love_store is not None:
            while True:
                expired_loves = await self._love_store.expire_by_window(
                    window=self._window, batch_size=PURGE_BATCH_SIZE
                )
                changed |= bool(expired_loves)
                if expired_loves:
                    logger.info("love.purge.expired %s", sorted(expired_loves.items()))
                if sum(expired_loves.values()) < PURGE_BATCH_SIZE:
                    break
        while True:
            expired = await self._store.expire_by_window(window=self._window, batch_size=PURGE_BATCH_SIZE)
            changed |= bool(expired)
            if expired:
                logger.info("scrobble.purge.expired %s", sorted(expired.items()))
            if sum(expired.values()) < PURGE_BATCH_SIZE:
                break
        while True:
            deleted = await self._store.delete_old_terminals(
                retention=self._retention, keep_accepted=KEEP_ACCEPTED_PER_USER, batch_size=PURGE_BATCH_SIZE
            )
            changed |= bool(deleted)
            if deleted:
                logger.info("scrobble.purge.deleted %s", sorted(deleted.items()))
            if sum(deleted.values()) < PURGE_BATCH_SIZE:
                break
        return changed


async def run_scrobble_purge_loop(
    stop_event: asyncio.Event,
    *,
    run_pass,
    interval_seconds: float = PURGE_INTERVAL_SECONDS,
) -> None:
    """Una pasada cada `interval_seconds`; un fallo se registra y el bucle sigue."""
    while not stop_event.is_set():
        try:
            await run_pass()
        except Exception as error:  # noqa: BLE001 - una pasada rota no tumba el bucle
            logger.error("scrobble.purge_failed (%s)", type(error).__name__)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
