"""Bucle horario de la contabilidad de cachés de Last.fm (M23b S16, D-64). Ver `lastfm/cache_usage_store.py`."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta

logger = logging.getLogger(__name__)

CACHE_USAGE_INTERVAL_SECONDS = timedelta(hours=1).total_seconds()


async def run_cache_usage_loop(
    stop_event: asyncio.Event,
    *,
    run_pass: Callable[[], Awaitable[object]],
    interval_seconds: float = CACHE_USAGE_INTERVAL_SECONDS,
) -> None:
    """Una pasada al arrancar y otra cada hora; un fallo se registra y el bucle sigue."""
    while not stop_event.is_set():
        try:
            await run_pass()
        except Exception as error:  # noqa: BLE001 - una pasada rota no tumba el bucle
            logger.error("lastfm.cache_usage_failed (%s)", type(error).__name__)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
