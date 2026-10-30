"""Único emisor de `NOTIFY melora_lastfm_scrobbling` (M22 S13, spec m22 §2.6).

Camino worker => api del evento `lastfm.scrobbling_changed`. La carga son sólo `{"user_id"}`: ni
filas, ni recuentos, ni nada de la cuenta de Last.fm. El evento llega al cliente con `data: {}` y
el cliente relee. Como en `link_notify`, el anunciador abre su propia transacción corta y se llama
cuando el cambio ya está confirmado.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

logger = logging.getLogger(__name__)

SCROBBLING_CHANNEL: Final = "melora_lastfm_scrobbling"

_NOTIFY = text("SELECT pg_notify(:channel, :payload)")


async def notify_scrobbling_changed(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    payload = json.dumps({"user_id": str(user_id)}, separators=(",", ":"))
    await connection.execute(_NOTIFY, {"channel": SCROBBLING_CHANNEL, "payload": payload})


def build_scrobbling_announcer(engine: AsyncEngine) -> Callable[[uuid.UUID], Awaitable[None]]:
    """El `on_changed(user_id)` de `ScrobbleOutboxStore` y el `on_scrobbles_changed` del servicio."""

    async def announce(user_id: uuid.UUID) -> None:
        try:
            async with engine.begin() as connection:
                await notify_scrobbling_changed(connection, user_id)
        except Exception as error:  # noqa: BLE001 - el cambio ya está confirmado; el aviso es accesorio
            # Sólo el tipo: el texto de un error de SQL arrastra los parámetros.
            logger.warning("lastfm.scrobbling.announce_failed (%s)", type(error).__name__)

    return announce
