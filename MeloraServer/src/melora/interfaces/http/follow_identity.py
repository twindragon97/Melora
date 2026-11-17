"""Seguir un artista es por identidad (M10 S25, D-205; `m10-external-library.md` §7.3b).

Library no une con tablas del catálogo: este módulo de la frontera HTTP compone
`catalog.artist_identity` con los dos almacenes de seguidos. Sin identidad
confirmada nada se fusiona y cada relación vive sola.

- Dejar de seguir desde cualquier lado borra **todas** las relaciones de esa
  identidad (la del catálogo y cada canal externo), en la transacción del llamador.
- Seguir **no** se refleja: seguir un lado no crea el otro.
- El resumen cuenta cada identidad externa una vez y ninguna que el usuario ya
  siga en el catálogo.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncConnection

from melora.catalog.artist_identity import channels_of_artist, resolve_catalog_artists
from melora.library.followed_artist_store import (
    delete_follow,
    followed_artist_ids_among,
    followed_at_of_artist,
)
from melora.library.followed_external_artist_store import (
    delete_external_follows,
    earliest_followed_at_among,
    list_followed_external_browse_ids,
)
from melora.platform.live_artist import lock_live_artist_id


async def count_external_follow_identities(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    """Seguidos externos distintos que no son un artista que el usuario ya sigue en el catálogo."""
    browse_ids = await list_followed_external_browse_ids(connection, user_id)
    mapping = await resolve_catalog_artists(connection, browse_ids)
    followed = await followed_artist_ids_among(connection, user_id, list(set(mapping.values())))
    unresolved = sum(1 for browse_id in browse_ids if browse_id not in mapping)
    return unresolved + len(set(mapping.values()) - followed)


async def unfollow_external_identity(
    connection: AsyncConnection, user_id: uuid.UUID, browse_id: str
) -> None:
    artist_id = (await resolve_catalog_artists(connection, [browse_id])).get(browse_id)
    if artist_id is None:
        await delete_external_follows(connection, user_id, [browse_id])
        return
    await unfollow_catalog_identity(connection, user_id, artist_id, extra_channels=[browse_id])


async def unfollow_catalog_identity(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    artist_id: uuid.UUID,
    *,
    extra_channels: list[str] | None = None,
) -> None:
    """Bloquea el artista aquí, no en el llamador: sin bloqueo queda una ventana entre resolver y
    borrar en la que un merge mueve el follow al superviviente y el DELETE no lo ve. Así cubre a
    los dos llamadores y la transacción toma un solo bloqueo."""
    live_artist_id = await lock_live_artist_id(connection, artist_id)
    channels = await channels_of_artist(connection, live_artist_id)
    await delete_external_follows(connection, user_id, [*channels, *(extra_channels or [])])
    await delete_follow(connection, user_id, live_artist_id)


async def followed_at_of_identity(
    connection: AsyncConnection, user_id: uuid.UUID, artist_id: uuid.UUID
) -> datetime | None:
    """Unión de las dos relaciones: la fecha más antigua, o `None` si no sigue ninguna."""
    dates = [
        await followed_at_of_artist(connection, user_id, artist_id),
        await earliest_followed_at_among(
            connection, user_id, await channels_of_artist(connection, artist_id)
        ),
    ]
    present = [date for date in dates if date is not None]
    return min(present) if present else None
