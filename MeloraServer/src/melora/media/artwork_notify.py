"""Único emisor de `NOTIFY melora_artwork` (m27-artwork §1.10, S4b2).

Lo llaman el paso 1, el paso 2, el colapso y el paso a `permanently_unavailable`.
La escucha es de S11a y no se confía en la carga: relee las filas. La carga es
sólo el `artwork_id`, un dato compartido que no dice nada de ningún usuario.

`pg_notify` entrega al confirmar la transacción de `conn`: se llama dentro de la
misma que escribe el cambio, para no avisar de algo que luego se deshace.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

ARTWORK_CHANNEL: Final = "melora_artwork"

_NOTIFY_SQL = text(
    "SELECT pg_notify(:channel, artwork_id) FROM unnest(CAST(:artwork_ids AS text[])) AS artwork_id"
)


async def notify_artwork_changed(connection: AsyncConnection, artwork_ids: Sequence[UUID]) -> None:
    unique_ids = list(dict.fromkeys(str(artwork_id) for artwork_id in artwork_ids))
    if not unique_ids:
        return
    await connection.execute(_NOTIFY_SQL, {"channel": ARTWORK_CHANNEL, "artwork_ids": unique_ids})
