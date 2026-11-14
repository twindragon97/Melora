"""Likes de pista (M10, `0027_library_saves`; `m10-saves.md` §2.2).

Todo va por el `user_id` de la sesión y recibe una conexión: el commit es del
llamador. No mira la visibilidad de la pista: lo que ya es del usuario se lista
y se consulta aunque haya dejado de verse (§2.2). Quién puede *dar* like
(`is_track_addable_by_user`) lo decide la ruta antes de llamar a `put_like`.

Este módulo no importa `playback` ni `catalog` (M9 §2.1); el cursor viene de
`platform/pagination.py`. No registra nada: un like es dato privado.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.library.models import TrackUserState
from melora.platform.live_track import lock_live_track_id
from melora.platform.pagination import decode_cursor

DEFAULT_LIKED_LIMIT = 50
MAX_LIKED_LIMIT = 200

_INSERT_LIKE = text(
    "INSERT INTO track_like (user_id, track_id) VALUES (:user_id, :track_id) "
    "ON CONFLICT (user_id, track_id) DO NOTHING RETURNING liked_at"
)

_SELECT_LIKE_DATE = text(
    "SELECT liked_at FROM track_like WHERE user_id = :user_id AND track_id = :track_id"
)

_DELETE_LIKE = text("DELETE FROM track_like WHERE user_id = :user_id AND track_id = :track_id")

_SELECT_FIRST_PAGE = text(
    "SELECT track_id, liked_at FROM track_like WHERE user_id = :user_id "
    "ORDER BY liked_at DESC, track_id DESC LIMIT :limit"
)

_SELECT_AFTER_CURSOR = text(
    "SELECT track_id, liked_at FROM track_like WHERE user_id = :user_id "
    "AND (liked_at, track_id) < (:cursor_liked_at, :cursor_track_id) "
    "ORDER BY liked_at DESC, track_id DESC LIMIT :limit"
)

_SELECT_ALL_LIKED_IDS = text("SELECT track_id FROM track_like WHERE user_id = :user_id")

_SELECT_LIKED_AMONG = text(
    "SELECT track_id FROM track_like WHERE user_id = :user_id AND track_id = ANY(:track_ids)"
)

# Una consulta por página, sin unir con el catálogo (frontera 2 de ADR-0003).
# `unnest` conserva las pistas sin like: salen con `liked_at` nulo.
_SELECT_USER_STATE = text(
    "SELECT ids.id AS track_id, tl.liked_at, "
    "EXISTS (SELECT 1 FROM playlist_item pi JOIN playlist p ON p.id = pi.playlist_id "
    "WHERE pi.track_id = ids.id AND p.user_id = :user_id AND p.deleted_at IS NULL) "
    "AS in_playlist "
    "FROM unnest(CAST(:track_ids AS uuid[])) AS ids(id) "
    "LEFT JOIN track_like tl ON tl.track_id = ids.id AND tl.user_id = :user_id"
)


@dataclass(frozen=True, slots=True)
class LikedTrack:
    track_id: uuid.UUID
    liked_at: datetime


async def count_liked_tracks(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    result = await connection.execute(
        text("SELECT count(*) FROM track_like WHERE user_id = :user_id"), {"user_id": user_id}
    )
    return int(result.scalar_one())


async def put_like(
    connection: AsyncConnection, user_id: uuid.UUID, track_id: uuid.UUID
) -> tuple[datetime, bool]:
    """Da like y devuelve `(liked_at, changed)`; si ya existía, la fecha **original** sin escribir.

    `changed` es `True` solo si esta llamada insertó la fila (M22 §6: lo que decide encolar).
    `melora_app` no tiene `UPDATE` sobre `track_like`, así que volver a dar like
    no puede mover la pista en Liked.
    """
    # M24d §4.6: con bloqueo y en esta transacción; un merge en curso espera a que acabemos o ya nos dio B.
    track_id = await lock_live_track_id(connection, track_id)
    params = {"user_id": user_id, "track_id": track_id}
    inserted = (await connection.execute(_INSERT_LIKE, params)).scalar_one_or_none()
    if inserted is not None:
        return inserted, True
    existing = (await connection.execute(_SELECT_LIKE_DATE, params)).scalar_one_or_none()
    if existing is not None:
        return existing, False
    # El like existía al insertar y otra petición lo borró antes de leerlo:
    # el `DO NOTHING` no devolvió fila y ya no hay fecha que leer. Un segundo
    # intento inserta limpio; que vuelva a fallar sería otro borrado concurrente.
    retried = (await connection.execute(_INSERT_LIKE, params)).scalar_one_or_none()
    if retried is not None:
        return retried, True
    # Otra petición volvió a darlo entre medias (DELETE y PUT concurrentes): el
    # reintento hizo `DO NOTHING`, pero la fila existe y se lee.
    return (await connection.execute(_SELECT_LIKE_DATE, params)).scalar_one(), False


async def delete_like(
    connection: AsyncConnection, user_id: uuid.UUID, track_id: uuid.UUID
) -> bool:
    """Quita el like y dice si había algo que quitar; si no, 204 igualmente (§2.2)."""
    track_id = await lock_live_track_id(connection, track_id)  # M24d §4.6: el merge ya movió el like de A a B
    result = await connection.execute(_DELETE_LIKE, {"user_id": user_id, "track_id": track_id})
    return result.rowcount > 0


async def list_liked_tracks(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    *,
    cursor: str | None,
    limit: int,
) -> list[LikedTrack]:
    """Hasta `limit` likes por `(liked_at DESC, track_id DESC)`, tras `cursor`.

    El llamador pide `limit + 1` para saber si hay otra página. Lanza
    `InvalidCursorError` antes de tocar la base si el cursor es ilegible.
    """
    if cursor is None:
        result = await connection.execute(_SELECT_FIRST_PAGE, {"user_id": user_id, "limit": limit})
    else:
        cursor_liked_at, cursor_track_id = decode_cursor(cursor)
        result = await connection.execute(
            _SELECT_AFTER_CURSOR,
            {
                "user_id": user_id,
                "cursor_liked_at": cursor_liked_at,
                "cursor_track_id": cursor_track_id,
                "limit": limit,
            },
        )
    return [LikedTrack(track_id=row.track_id, liked_at=row.liked_at) for row in result]


async def list_all_liked_track_ids(
    connection: AsyncConnection, user_id: uuid.UUID
) -> list[uuid.UUID]:
    """Todas las pistas likeadas del usuario, sin orden: base del resumen de descarga de Liked."""
    result = await connection.execute(_SELECT_ALL_LIKED_IDS, {"user_id": user_id})
    return [row.track_id for row in result]


async def liked_among(
    connection: AsyncConnection, user_id: uuid.UUID, track_ids: list[uuid.UUID]
) -> frozenset[uuid.UUID]:
    """Subconjunto de `track_ids` que el usuario tiene en Liked (`contains`, §2.2.3)."""
    if not track_ids:
        return frozenset()
    result = await connection.execute(
        _SELECT_LIKED_AMONG, {"user_id": user_id, "track_ids": list(track_ids)}
    )
    return frozenset(row.track_id for row in result)


async def load_user_states(
    connection: AsyncConnection, user_id: uuid.UUID, track_ids: list[uuid.UUID]
) -> dict[uuid.UUID, TrackUserState]:
    """`user_state` de cada pista de una página, en una sola consulta (§2.2.4).

    `in_library` es el like **o** estar en una playlist viva del usuario. Toda
    pista pedida tiene entrada, esté o no en la biblioteca.
    """
    unique_ids = list(dict.fromkeys(track_ids))
    if not unique_ids:
        return {}
    result = await connection.execute(
        _SELECT_USER_STATE, {"user_id": user_id, "track_ids": unique_ids}
    )
    return {
        row.track_id: TrackUserState(
            is_liked=row.liked_at is not None,
            added_at=row.liked_at,
            in_library=row.liked_at is not None or row.in_playlist,
        )
        for row in result
    }
