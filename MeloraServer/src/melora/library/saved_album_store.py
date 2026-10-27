"""Álbumes guardados (M10, `0027_library_saves`; `m10-saves.md` §2.2).

Misma forma que `like_store`: todo va por el `user_id` de la sesión, recibe una
conexión y el commit es del llamador. No mira si el álbum existe ni si se ve:
quién puede *guardar* lo decide la ruta (S9) antes de `put_saved_album`, y lo ya
guardado se lista aunque haya dejado de verse (§2.2.2). Devuelve sólo ids y
fechas; los metadatos del álbum los compone la API (frontera 2 de ADR-0003).

No importa `playback` ni `catalog` y no registra nada: guardar un álbum es dato
privado.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.pagination import decode_cursor

DEFAULT_SAVED_ALBUMS_LIMIT = 50
MAX_SAVED_ALBUMS_LIMIT = 200

_INSERT_SAVE = text(
    "INSERT INTO saved_album (user_id, album_id) VALUES (:user_id, :album_id) "
    "ON CONFLICT (user_id, album_id) DO NOTHING RETURNING saved_at"
)

_INSERT_SAVE_AT = text(
    "INSERT INTO saved_album (user_id, album_id, saved_at) "
    "VALUES (:user_id, :album_id, :saved_at) ON CONFLICT (user_id, album_id) DO NOTHING"
)

_SELECT_SAVE_DATE = text(
    "SELECT saved_at FROM saved_album WHERE user_id = :user_id AND album_id = :album_id"
)

_DELETE_SAVE = text("DELETE FROM saved_album WHERE user_id = :user_id AND album_id = :album_id")

_COUNT_SAVES = text("SELECT count(*) FROM saved_album WHERE user_id = :user_id")

_SELECT_FIRST_PAGE = text(
    "SELECT album_id, saved_at FROM saved_album WHERE user_id = :user_id "
    "ORDER BY saved_at DESC, album_id DESC LIMIT :limit"
)

_SELECT_AFTER_CURSOR = text(
    "SELECT album_id, saved_at FROM saved_album WHERE user_id = :user_id "
    "AND (saved_at, album_id) < (:cursor_saved_at, :cursor_album_id) "
    "ORDER BY saved_at DESC, album_id DESC LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class SavedAlbum:
    album_id: uuid.UUID
    saved_at: datetime


async def count_saved_albums(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    result = await connection.execute(_COUNT_SAVES, {"user_id": user_id})
    return int(result.scalar_one())


async def put_saved_album(
    connection: AsyncConnection, user_id: uuid.UUID, album_id: uuid.UUID
) -> datetime:
    """Guarda el álbum y devuelve `saved_at`; si ya estaba, la fecha **original**.

    `melora_app` no tiene `UPDATE` sobre `saved_album`, así que volver a guardar
    no puede mover el álbum en la lista.
    """
    params = {"user_id": user_id, "album_id": album_id}
    inserted = (await connection.execute(_INSERT_SAVE, params)).scalar_one_or_none()
    if inserted is not None:
        return inserted
    existing = (await connection.execute(_SELECT_SAVE_DATE, params)).scalar_one_or_none()
    if existing is not None:
        return existing
    # Estaba guardado al insertar y otra petición lo borró antes de leerlo: el
    # `DO NOTHING` no devolvió fila y ya no hay fecha. Un segundo intento
    # inserta limpio; que vuelva a fallar sería otro borrado concurrente.
    retried = (await connection.execute(_INSERT_SAVE, params)).scalar_one_or_none()
    if retried is not None:
        return retried
    # Otra petición volvió a guardarlo entre medias (DELETE y PUT concurrentes): el
    # reintento hizo `DO NOTHING`, pero la fila existe y se lee.
    return (await connection.execute(_SELECT_SAVE_DATE, params)).scalar_one()


async def put_saved_album_at(
    connection: AsyncConnection, user_id: uuid.UUID, album_id: uuid.UUID, saved_at: datetime
) -> None:
    """Guarda el álbum con una fecha dada (la conversión de lo antiguo conserva la original).

    Si ya estaba guardado no cambia nada, ni la fecha.
    """
    await connection.execute(
        _INSERT_SAVE_AT, {"user_id": user_id, "album_id": album_id, "saved_at": saved_at}
    )


async def delete_saved_album(
    connection: AsyncConnection, user_id: uuid.UUID, album_id: uuid.UUID
) -> None:
    """Quita el álbum; si no estaba guardado, no hace nada (204 igualmente)."""
    await connection.execute(_DELETE_SAVE, {"user_id": user_id, "album_id": album_id})


async def saved_at_of_album(
    connection: AsyncConnection, user_id: uuid.UUID, album_id: uuid.UUID
) -> datetime | None:
    """Fecha en que el usuario guardó el álbum, o `None` si no lo tiene guardado.

    Es lo que necesita la página de un álbum para su `user_state` (§2.2.5).
    """
    result = await connection.execute(
        _SELECT_SAVE_DATE, {"user_id": user_id, "album_id": album_id}
    )
    return result.scalar_one_or_none()


async def list_saved_albums(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    *,
    cursor: str | None,
    limit: int,
) -> list[SavedAlbum]:
    """Hasta `limit` álbumes por `(saved_at DESC, album_id DESC)`, tras `cursor`.

    El llamador pide `limit + 1` para saber si hay otra página. Lanza
    `InvalidCursorError` antes de tocar la base si el cursor es ilegible.
    """
    if cursor is None:
        result = await connection.execute(_SELECT_FIRST_PAGE, {"user_id": user_id, "limit": limit})
    else:
        cursor_saved_at, cursor_album_id = decode_cursor(cursor)
        result = await connection.execute(
            _SELECT_AFTER_CURSOR,
            {
                "user_id": user_id,
                "cursor_saved_at": cursor_saved_at,
                "cursor_album_id": cursor_album_id,
                "limit": limit,
            },
        )
    return [SavedAlbum(album_id=row.album_id, saved_at=row.saved_at) for row in result]
