"""Único emisor de `NOTIFY melora_account_links` (M21 S8, spec m21 §2.8, ADR-0033 punto 10).

Es el camino worker => api: el sondeo corre en el worker y el hub vive en la api, así que el aviso
viaja por la base, como `melora_imports` en M20. La carga son sólo `{"user_id", "state"}`: nunca el
usuario de Last.fm ni nada de la cuenta. `state` es una pista; el listener comprueba que el usuario
existe antes de entregar y el cliente relee el estado real al recibirla.

`pg_notify` entrega al confirmar la transacción de `connection`. Los emisores llaman a `on_changed`
cuando el cambio ya está confirmado, así que el anunciador abre su propia transacción corta: no se
avisa de algo que se deshizo.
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

ACCOUNT_LINKS_CHANNEL: Final = "melora_account_links"

# `auth_error` aún no lo emite nadie (§1.8), pero es parte del contrato con el cliente.
LINK_EVENT_STATES: Final = frozenset({"linked", "unlinked", "pending", "failed", "auth_error"})

_NOTIFY = text("SELECT pg_notify(:channel, :payload)")


async def notify_link_changed(connection: AsyncConnection, user_id: uuid.UUID, state: str) -> None:
    if state not in LINK_EVENT_STATES:
        raise ValueError("estado de vinculación desconocido")
    payload = json.dumps({"user_id": str(user_id), "state": state}, separators=(",", ":"))
    await connection.execute(_NOTIFY, {"channel": ACCOUNT_LINKS_CHANNEL, "payload": payload})


def build_link_announcer(engine: AsyncEngine) -> Callable[[uuid.UUID, str], Awaitable[None]]:
    """El `on_changed(user_id, hint)` de `LastFmLinkService` y `LinkPoller`."""

    async def announce(user_id: uuid.UUID, hint: str) -> None:
        try:
            async with engine.begin() as connection:
                await notify_link_changed(connection, user_id, hint)
        except Exception as error:  # noqa: BLE001 - el cambio ya está confirmado; el aviso es accesorio
            # Sólo el tipo: el texto de un error de SQL arrastra los parámetros.
            logger.warning("lastfm.link.announce_failed (%s)", type(error).__name__)

    return announce
