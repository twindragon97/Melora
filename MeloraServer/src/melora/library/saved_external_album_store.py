"""Albumes externos guardados (M10 S18 prima, `0029_external_library`; `m10-external-library.md` §7.4).

Gemelo de `followed_external_artist_store`: todo va por el `user_id` de la
sesion, recibe una conexion y el commit es del llamador. Clave natural
`(user_id, provider, browse_id)`; `id` lo genera la aplicacion y solo desempata
el cursor.

El titulo y el artista los pone el llamador (la ruta los lee del proveedor, nunca
del cliente). Guardar no escribe el catalogo compartido. `melora_app` no tiene
`UPDATE`: volver a guardar conserva la fecha, el titulo y el artista originales.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.library.followed_external_artist_store import EXTERNAL_PROVIDER
from melora.platform.pagination import decode_cursor

DEFAULT_SAVED_EXTERNAL_ALBUMS_LIMIT = 50
MAX_SAVED_EXTERNAL_ALBUMS_LIMIT = 200

_INSERT_SAVE = text(
    "INSERT INTO saved_external_album "
    "(id, user_id, provider, browse_id, title, artist_name, artwork_id) "
    "VALUES (:id, :user_id, :provider, :browse_id, :title, :artist_name, :artwork_id) "
    "ON CONFLICT (user_id, provider, browse_id) DO NOTHING RETURNING saved_at"
)

_SELECT_SAVE_DATE = text(
    "SELECT saved_at FROM saved_external_album "
    "WHERE user_id = :user_id AND provider = :provider AND browse_id = :browse_id"
)

_DELETE_SAVE = text(
    "DELETE FROM saved_external_album "
    "WHERE user_id = :user_id AND provider = :provider AND browse_id = :browse_id"
)

_COUNT_SAVES = text("SELECT count(*) FROM saved_external_album WHERE user_id = :user_id")

_SELECT_FIRST_PAGE = text(
    "SELECT id, provider, browse_id, title, artist_name, saved_at, artwork_id "
    "FROM saved_external_album "
    "WHERE user_id = :user_id "
    "ORDER BY saved_at DESC, id DESC LIMIT :limit"
)

_SELECT_AFTER_CURSOR = text(
    "SELECT id, provider, browse_id, title, artist_name, saved_at, artwork_id "
    "FROM saved_external_album "
    "WHERE user_id = :user_id AND (saved_at, id) < (:cursor_saved_at, :cursor_id) "
    "ORDER BY saved_at DESC, id DESC LIMIT :limit"
)

_SELECT_BY_BROWSE_IDS = text(
    "SELECT id, browse_id, artwork_id FROM saved_external_album "
    "WHERE user_id = :user_id AND provider = :provider "
    "AND browse_id = ANY(CAST(:browse_ids AS text[]))"
)


@dataclass(frozen=True, slots=True)
class SavedExternalAlbum:
    id: uuid.UUID
    provider: str
    browse_id: str
    title: str
    artist_name: str | None
    saved_at: datetime
    artwork_id: uuid.UUID | None = None


async def count_saved_external_albums(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    result = await connection.execute(_COUNT_SAVES, {"user_id": user_id})
    return int(result.scalar_one())


async def saved_artwork_by_browse_id(
    connection: AsyncConnection, user_id: uuid.UUID, browse_ids: Sequence[str]
) -> dict[str, tuple[uuid.UUID, uuid.UUID | None]]:
    """`browse_id -> (clave primaria, artwork_id)` de los guardados **de ese usuario**; una consulta."""
    if not browse_ids:
        return {}
    result = await connection.execute(
        _SELECT_BY_BROWSE_IDS,
        {"user_id": user_id, "provider": EXTERNAL_PROVIDER, "browse_ids": list(browse_ids)},
    )
    return {row.browse_id: (row.id, row.artwork_id) for row in result}


async def put_external_save(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    browse_id: str,
    title: str,
    artist_name: str | None,
    artwork_id: uuid.UUID | None = None,
) -> datetime:
    """Guarda el album y devuelve `saved_at`; si ya estaba guardado, la fecha **original**.

    Si ya estaba, `title`, `artist_name` y `artwork_id` se ignoran. `artwork_id` (M27) lo
    resuelve la ruta desde las imagenes del proveedor, nunca el cliente.
    """
    lookup = {"user_id": user_id, "provider": EXTERNAL_PROVIDER, "browse_id": browse_id}
    insert = {
        **lookup,
        "id": uuid.uuid4(),
        "title": title,
        "artist_name": artist_name,
        "artwork_id": artwork_id,
    }
    inserted = (await connection.execute(_INSERT_SAVE, insert)).scalar_one_or_none()
    if inserted is not None:
        return inserted
    existing = (await connection.execute(_SELECT_SAVE_DATE, lookup)).scalar_one_or_none()
    if existing is not None:
        return existing
    # Estaba guardado al insertar y otra peticion lo borro antes de leerlo: un
    # segundo intento inserta limpio.
    retried = (await connection.execute(_INSERT_SAVE, insert)).scalar_one_or_none()
    if retried is not None:
        return retried
    # DELETE y PUT concurrentes otra vez: la fila existe y se lee.
    return (await connection.execute(_SELECT_SAVE_DATE, lookup)).scalar_one()


async def delete_external_save(
    connection: AsyncConnection, user_id: uuid.UUID, browse_id: str
) -> None:
    """Quita el album; si no estaba guardado, no hace nada (204 igualmente)."""
    await connection.execute(
        _DELETE_SAVE,
        {"user_id": user_id, "provider": EXTERNAL_PROVIDER, "browse_id": browse_id},
    )


async def saved_at_of_external_album(
    connection: AsyncConnection, user_id: uuid.UUID, browse_id: str
) -> datetime | None:
    """Fecha en que el usuario guardo el album, o `None` si no lo tiene guardado."""
    result = await connection.execute(
        _SELECT_SAVE_DATE,
        {"user_id": user_id, "provider": EXTERNAL_PROVIDER, "browse_id": browse_id},
    )
    return result.scalar_one_or_none()


async def list_saved_external_albums(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    *,
    cursor: str | None,
    limit: int,
) -> list[SavedExternalAlbum]:
    """Hasta `limit` albumes por `(saved_at DESC, id DESC)`, tras `cursor`.

    El llamador pide `limit + 1` y construye el cursor con `(saved_at, id)` de la
    ultima fila. Lanza `InvalidCursorError` antes de tocar la base si es ilegible.
    """
    if cursor is None:
        result = await connection.execute(_SELECT_FIRST_PAGE, {"user_id": user_id, "limit": limit})
    else:
        cursor_saved_at, cursor_id = decode_cursor(cursor)
        result = await connection.execute(
            _SELECT_AFTER_CURSOR,
            {
                "user_id": user_id,
                "cursor_saved_at": cursor_saved_at,
                "cursor_id": cursor_id,
                "limit": limit,
            },
        )
    return [
        SavedExternalAlbum(
            id=row.id,
            provider=row.provider,
            browse_id=row.browse_id,
            title=row.title,
            artist_name=row.artist_name,
            saved_at=row.saved_at,
            artwork_id=row.artwork_id,
        )
        for row in result
    ]
