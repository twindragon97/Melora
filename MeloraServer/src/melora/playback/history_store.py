"""Lectura paginada del historial de escuchas (M8 S4, `m8-library.md` §2.4.1).

Devuelve escuchas (ids, hora, contexto); no compone filas de pista: eso es de la
ruta (ADR-0003, ADR-0011 §8). Recibe una conexión; el `user_id` es siempre el de
la sesión. Este módulo no registra nada: una escucha es dato privado.

Orden `(started_at DESC, id DESC)`, el mismo del índice `ix_listen_user_started`.
El cursor codifica la pareja de la última fila entregada, así que una escucha
nueva (más reciente que el cursor) no se cuela en páginas siguientes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.acquisition.store import resolve_live_track_ids
from melora.platform.pagination import InvalidCursorError, decode_cursor

HISTORY_WINDOW = timedelta(days=30)
DEFAULT_HISTORY_LIMIT = 50
MAX_HISTORY_LIMIT = 100

_SELECT_COLUMNS = (
    "SELECT id, track_id, started_at, context_kind, context_album_id, "
    "context_artist_id, context_genre, context_playlist_id, "
    "context_external_album_browse_id, context_external_album_title"
)

_SELECT_FIRST_PAGE = text(
    _SELECT_COLUMNS + " FROM listen "
    "WHERE user_id = :user_id AND started_at >= :window_start "
    "ORDER BY started_at DESC, id DESC LIMIT :limit"
)

_SELECT_AFTER_CURSOR = text(
    _SELECT_COLUMNS + " FROM listen "
    "WHERE user_id = :user_id AND started_at >= :window_start "
    "AND (started_at, id) < (:cursor_started_at, :cursor_id) "
    "ORDER BY started_at DESC, id DESC LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class HistoryListen:
    listen_id: uuid.UUID
    track_id: uuid.UUID
    started_at: datetime
    context_kind: str
    context_id: str | None
    #: Solo `external_album`: foto del título (`context_id` es su browse id).
    external_album_title: str | None = None


def window_start(now: datetime) -> datetime:
    """Ventana móvil de 30 × 24 h, independiente de la zona horaria (D-168)."""
    return now - HISTORY_WINDOW


def _context_id(row: Row[Any]) -> str | None:
    """`search`/`liked_songs`/`other` no tienen id; un álbum o artista borrado deja `None` (SET NULL).

    Una playlist borrada (blando) conserva su id: el cliente recibe 404 al abrirla.
    """
    if row.context_playlist_id is not None:
        return str(row.context_playlist_id)
    if row.context_album_id is not None:
        return str(row.context_album_id)
    if row.context_artist_id is not None:
        return str(row.context_artist_id)
    if row.context_external_album_browse_id is not None:
        return row.context_external_album_browse_id  # type: ignore[no-any-return]
    return row.context_genre  # type: ignore[no-any-return]


async def list_history(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    *,
    window_start_at: datetime,
    cursor: str | None,
    limit: int,
) -> list[HistoryListen]:
    """Hasta `limit` escuchas del usuario dentro de la ventana, tras `cursor`.

    El llamador pide `limit + 1` para saber si hay otra página. Lanza
    `InvalidCursorError` antes de tocar la base si el cursor es ilegible.
    """
    if cursor is None:
        result = await connection.execute(
            _SELECT_FIRST_PAGE,
            {"user_id": user_id, "window_start": window_start_at, "limit": limit},
        )
    else:
        cursor_started_at, cursor_id = decode_cursor(cursor)
        result = await connection.execute(
            _SELECT_AFTER_CURSOR,
            {
                "user_id": user_id,
                "window_start": window_start_at,
                "cursor_started_at": cursor_started_at,
                "cursor_id": cursor_id,
                "limit": limit,
            },
        )
    rows = list(result)
    # `listen` no se reescribe al fusionar (spec m24d-merge §4.2): las escuchas de la
    # pista absorbida conservan su id y se resuelven aquí, en la lectura, una vez por
    # página. Los consumidores deduplican por `track_id`, así que tiene que salir ya
    # resuelto o la superviviente aparecería dos veces.
    live_ids = await resolve_live_track_ids(connection, list({row.track_id for row in rows}))
    return [
        HistoryListen(
            listen_id=row.id,
            track_id=live_ids[row.track_id],
            started_at=row.started_at,
            context_kind=row.context_kind,
            context_id=_context_id(row),
            external_album_title=row.context_external_album_title,
        )
        for row in rows
    ]
