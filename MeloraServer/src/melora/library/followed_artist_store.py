"""Artistas seguidos (M10, `0027_library_saves`; `m10-saves.md` §2.2).

Misma forma que `like_store`: todo va por el `user_id` de la sesión, recibe una
conexión y el commit es del llamador. No mira si el artista se ve: quién puede
*seguir* (`artist_visible_sql`) lo decide la ruta (S9) antes de `put_follow`, y
lo ya seguido se lista aunque haya dejado de verse (§2.2.2).

El listado trae `album_count` en la **misma consulta**: los álbumes cuyo
`primary_artist_id` es el artista, la regla de la página del artista (§1.1). Es
la única lectura de una tabla del catálogo que hace `library`, y la pide la
especificación para no hacer una consulta por artista. Los metadatos del
artista los compone la API (frontera 2 de ADR-0003).

No importa `playback` ni `catalog` y no registra nada: seguir es dato privado.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.pagination import decode_cursor

DEFAULT_FOLLOWED_ARTISTS_LIMIT = 50
MAX_FOLLOWED_ARTISTS_LIMIT = 200

_INSERT_FOLLOW = text(
    "INSERT INTO followed_artist (user_id, artist_id) VALUES (:user_id, :artist_id) "
    "ON CONFLICT (user_id, artist_id) DO NOTHING RETURNING followed_at"
)

_SELECT_FOLLOW_DATE = text(
    "SELECT followed_at FROM followed_artist WHERE user_id = :user_id AND artist_id = :artist_id"
)

_DELETE_FOLLOW = text(
    "DELETE FROM followed_artist WHERE user_id = :user_id AND artist_id = :artist_id"
)

_COUNT_FOLLOWS = text("SELECT count(*) FROM followed_artist WHERE user_id = :user_id")

# `album_count` es una subconsulta correlacionada: se evalúa sólo para las filas
# de la página (`LIMIT`) y usa `ix_album_primary_artist_release`.
_SELECT_FIRST_PAGE = text(
    "SELECT fa.artist_id, fa.followed_at, "
    "(SELECT count(*) FROM album al WHERE al.primary_artist_id = fa.artist_id) AS album_count "
    "FROM followed_artist fa WHERE fa.user_id = :user_id "
    "ORDER BY fa.followed_at DESC, fa.artist_id DESC LIMIT :limit"
)

_SELECT_AFTER_CURSOR = text(
    "SELECT fa.artist_id, fa.followed_at, "
    "(SELECT count(*) FROM album al WHERE al.primary_artist_id = fa.artist_id) AS album_count "
    "FROM followed_artist fa WHERE fa.user_id = :user_id "
    "AND (fa.followed_at, fa.artist_id) < (:cursor_followed_at, :cursor_artist_id) "
    "ORDER BY fa.followed_at DESC, fa.artist_id DESC LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class FollowedArtist:
    artist_id: uuid.UUID
    followed_at: datetime
    album_count: int


async def count_followed_artists(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    result = await connection.execute(_COUNT_FOLLOWS, {"user_id": user_id})
    return int(result.scalar_one())


async def put_follow(
    connection: AsyncConnection, user_id: uuid.UUID, artist_id: uuid.UUID
) -> datetime:
    """Sigue al artista y devuelve `followed_at`; si ya lo seguía, la fecha **original**.

    `melora_app` no tiene `UPDATE` sobre `followed_artist`, así que volver a
    seguir no puede mover al artista en la lista.
    """
    params = {"user_id": user_id, "artist_id": artist_id}
    inserted = (await connection.execute(_INSERT_FOLLOW, params)).scalar_one_or_none()
    if inserted is not None:
        return inserted
    existing = (await connection.execute(_SELECT_FOLLOW_DATE, params)).scalar_one_or_none()
    if existing is not None:
        return existing
    # Lo seguía al insertar y otra petición lo borró antes de leerlo: el
    # `DO NOTHING` no devolvió fila y ya no hay fecha. Un segundo intento
    # inserta limpio; que vuelva a fallar sería otro borrado concurrente.
    retried = (await connection.execute(_INSERT_FOLLOW, params)).scalar_one_or_none()
    if retried is not None:
        return retried
    # Otra petición volvió a seguirlo entre medias (DELETE y PUT concurrentes): el
    # reintento hizo `DO NOTHING`, pero la fila existe y se lee.
    return (await connection.execute(_SELECT_FOLLOW_DATE, params)).scalar_one()


async def delete_follow(
    connection: AsyncConnection, user_id: uuid.UUID, artist_id: uuid.UUID
) -> None:
    """Deja de seguir; si no lo seguía, no hace nada (204 igualmente)."""
    await connection.execute(_DELETE_FOLLOW, {"user_id": user_id, "artist_id": artist_id})


async def followed_at_of_artist(
    connection: AsyncConnection, user_id: uuid.UUID, artist_id: uuid.UUID
) -> datetime | None:
    """Fecha en que el usuario empezó a seguir al artista, o `None` si no lo sigue.

    Es lo que necesita la página de un artista para su `user_state` (§2.2.5).
    """
    result = await connection.execute(
        _SELECT_FOLLOW_DATE, {"user_id": user_id, "artist_id": artist_id}
    )
    return result.scalar_one_or_none()


async def list_followed_artists(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    *,
    cursor: str | None,
    limit: int,
) -> list[FollowedArtist]:
    """Hasta `limit` artistas por `(followed_at DESC, artist_id DESC)`, tras `cursor`.

    El llamador pide `limit + 1` para saber si hay otra página. Lanza
    `InvalidCursorError` antes de tocar la base si el cursor es ilegible.
    """
    if cursor is None:
        result = await connection.execute(_SELECT_FIRST_PAGE, {"user_id": user_id, "limit": limit})
    else:
        cursor_followed_at, cursor_artist_id = decode_cursor(cursor)
        result = await connection.execute(
            _SELECT_AFTER_CURSOR,
            {
                "user_id": user_id,
                "cursor_followed_at": cursor_followed_at,
                "cursor_artist_id": cursor_artist_id,
                "limit": limit,
            },
        )
    return [
        FollowedArtist(
            artist_id=row.artist_id,
            followed_at=row.followed_at,
            album_count=int(row.album_count),
        )
        for row in result
    ]


_SELECT_FOLLOWED_AMONG = text(
    "SELECT artist_id FROM followed_artist "
    "WHERE user_id = :user_id AND artist_id = ANY(CAST(:artist_ids AS uuid[]))"
)


async def followed_artist_ids_among(
    connection: AsyncConnection, user_id: uuid.UUID, artist_ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    """Cuáles de esos artistas sigue el usuario en el catálogo."""
    if not artist_ids:
        return set()
    result = await connection.execute(
        _SELECT_FOLLOWED_AMONG, {"user_id": user_id, "artist_ids": list(artist_ids)}
    )
    return {row.artist_id for row in result}
