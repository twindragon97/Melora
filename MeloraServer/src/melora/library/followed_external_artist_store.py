"""Artistas externos seguidos (M10 S15, `0029_external_library`; `m10-external-library.md` §7.3).

Misma forma que `followed_artist_store`: todo va por el `user_id` de la sesión,
recibe una conexión y el commit es del llamador. La clave natural es
`(user_id, provider, browse_id)`; `id` lo genera la aplicación y sólo sirve de
desempate del cursor, para reutilizar `encode_cursor`.

El **nombre** lo pone el llamador (la ruta lo lee del proveedor, nunca del
cliente): el almacén no habla con ningún proveedor y no valida la forma del
`browse_id`, que es de `is_artist_browse_id` en la frontera. `melora_app` no
tiene `UPDATE`, así que volver a seguir conserva la fecha y el nombre originales.

No importa `catalog` ni `playback` y no registra nada: seguir es dato privado.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.pagination import decode_cursor

# Único proveedor que admite el CHECK de la tabla (`_EXTERNAL_PROVIDERS`, 0029).
EXTERNAL_PROVIDER = "youtube_music"

DEFAULT_FOLLOWED_EXTERNAL_ARTISTS_LIMIT = 50
MAX_FOLLOWED_EXTERNAL_ARTISTS_LIMIT = 200

_INSERT_FOLLOW = text(
    "INSERT INTO followed_external_artist (id, user_id, provider, browse_id, name, artwork_id) "
    "VALUES (:id, :user_id, :provider, :browse_id, :name, :artwork_id) "
    "ON CONFLICT (user_id, provider, browse_id) DO NOTHING RETURNING followed_at"
)

_SELECT_FOLLOW_DATE = text(
    "SELECT followed_at FROM followed_external_artist "
    "WHERE user_id = :user_id AND provider = :provider AND browse_id = :browse_id"
)

_DELETE_FOLLOW = text(
    "DELETE FROM followed_external_artist "
    "WHERE user_id = :user_id AND provider = :provider AND browse_id = :browse_id"
)

_COUNT_FOLLOWS = text("SELECT count(*) FROM followed_external_artist WHERE user_id = :user_id")

_SELECT_FIRST_PAGE = text(
    "SELECT id, provider, browse_id, name, followed_at, artwork_id "
    "FROM followed_external_artist "
    "WHERE user_id = :user_id "
    "ORDER BY followed_at DESC, id DESC LIMIT :limit"
)

_SELECT_AFTER_CURSOR = text(
    "SELECT id, provider, browse_id, name, followed_at, artwork_id "
    "FROM followed_external_artist "
    "WHERE user_id = :user_id AND (followed_at, id) < (:cursor_followed_at, :cursor_id) "
    "ORDER BY followed_at DESC, id DESC LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class FollowedExternalArtist:
    id: uuid.UUID
    provider: str
    browse_id: str
    name: str
    followed_at: datetime
    artwork_id: uuid.UUID | None = None


async def count_followed_external_artists(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    result = await connection.execute(_COUNT_FOLLOWS, {"user_id": user_id})
    return int(result.scalar_one())


async def put_external_follow(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    browse_id: str,
    name: str,
    artwork_id: uuid.UUID | None = None,
) -> datetime:
    """Sigue al artista y devuelve `followed_at`; si ya lo seguía, la fecha **original**.

    Si ya lo seguía, `name` y `artwork_id` se ignoran: no hay `UPDATE` y la foto del
    nombre es la del primer seguimiento. `artwork_id` (M27) lo resuelve la ruta desde las
    imagenes del proveedor, nunca el cliente.
    """
    lookup = {"user_id": user_id, "provider": EXTERNAL_PROVIDER, "browse_id": browse_id}
    insert = {**lookup, "id": uuid.uuid4(), "name": name, "artwork_id": artwork_id}
    inserted = (await connection.execute(_INSERT_FOLLOW, insert)).scalar_one_or_none()
    if inserted is not None:
        return inserted
    existing = (await connection.execute(_SELECT_FOLLOW_DATE, lookup)).scalar_one_or_none()
    if existing is not None:
        return existing
    # Lo seguía al insertar y otra petición lo borró antes de leerlo: un segundo
    # intento inserta limpio.
    retried = (await connection.execute(_INSERT_FOLLOW, insert)).scalar_one_or_none()
    if retried is not None:
        return retried
    # DELETE y PUT concurrentes otra vez: la fila existe y se lee.
    return (await connection.execute(_SELECT_FOLLOW_DATE, lookup)).scalar_one()


async def delete_external_follow(
    connection: AsyncConnection, user_id: uuid.UUID, browse_id: str
) -> None:
    """Deja de seguir; si no lo seguía, no hace nada (204 igualmente)."""
    await connection.execute(
        _DELETE_FOLLOW,
        {"user_id": user_id, "provider": EXTERNAL_PROVIDER, "browse_id": browse_id},
    )


async def followed_at_of_external_artist(
    connection: AsyncConnection, user_id: uuid.UUID, browse_id: str
) -> datetime | None:
    """Fecha en que el usuario empezó a seguir al artista, o `None` si no lo sigue."""
    result = await connection.execute(
        _SELECT_FOLLOW_DATE,
        {"user_id": user_id, "provider": EXTERNAL_PROVIDER, "browse_id": browse_id},
    )
    return result.scalar_one_or_none()


async def list_followed_external_artists(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    *,
    cursor: str | None,
    limit: int,
) -> list[FollowedExternalArtist]:
    """Hasta `limit` artistas por `(followed_at DESC, id DESC)`, tras `cursor`.

    El llamador pide `limit + 1` para saber si hay otra página y construye el
    cursor con `(followed_at, id)` de la última fila. Lanza `InvalidCursorError`
    antes de tocar la base si el cursor es ilegible.
    """
    if cursor is None:
        result = await connection.execute(_SELECT_FIRST_PAGE, {"user_id": user_id, "limit": limit})
    else:
        cursor_followed_at, cursor_id = decode_cursor(cursor)
        result = await connection.execute(
            _SELECT_AFTER_CURSOR,
            {
                "user_id": user_id,
                "cursor_followed_at": cursor_followed_at,
                "cursor_id": cursor_id,
                "limit": limit,
            },
        )
    return [
        FollowedExternalArtist(
            id=row.id,
            provider=row.provider,
            browse_id=row.browse_id,
            name=row.name,
            followed_at=row.followed_at,
            artwork_id=row.artwork_id,
        )
        for row in result
    ]


_SELECT_ALL_BROWSE_IDS = text(
    "SELECT browse_id FROM followed_external_artist WHERE user_id = :user_id"
)

_DELETE_MANY_FOLLOWS = text(
    "DELETE FROM followed_external_artist "
    "WHERE user_id = :user_id AND provider = :provider "
    "AND browse_id = ANY(CAST(:browse_ids AS text[]))"
)

_SELECT_EARLIEST_AMONG = text(
    "SELECT min(followed_at) FROM followed_external_artist "
    "WHERE user_id = :user_id AND provider = :provider "
    "AND browse_id = ANY(CAST(:browse_ids AS text[]))"
)


async def list_followed_external_browse_ids(
    connection: AsyncConnection, user_id: uuid.UUID
) -> list[str]:
    result = await connection.execute(_SELECT_ALL_BROWSE_IDS, {"user_id": user_id})
    return [row.browse_id for row in result]


async def delete_external_follows(
    connection: AsyncConnection, user_id: uuid.UUID, browse_ids: list[str]
) -> None:
    """Deja de seguir todos los canales dados; los que no seguía se ignoran."""
    if not browse_ids:
        return
    await connection.execute(
        _DELETE_MANY_FOLLOWS,
        {"user_id": user_id, "provider": EXTERNAL_PROVIDER, "browse_ids": list(browse_ids)},
    )


async def earliest_followed_at_among(
    connection: AsyncConnection, user_id: uuid.UUID, browse_ids: list[str]
) -> datetime | None:
    """La fecha más antigua de seguimiento entre esos canales, o `None` si no sigue ninguno."""
    if not browse_ids:
        return None
    result = await connection.execute(
        _SELECT_EARLIEST_AMONG,
        {"user_id": user_id, "provider": EXTERNAL_PROVIDER, "browse_ids": list(browse_ids)},
    )
    return result.scalar_one_or_none()
