"""Lectura paginada del historial de escuchas (M8 S4, `m8-library.md` §2.4.1).

Devuelve escuchas (ids, hora, contexto); no compone filas de pista: eso es de la
ruta (ADR-0003, ADR-0011 §8). Recibe una conexión; el `user_id` es siempre el de
la sesión. Este módulo no registra nada: una escucha es dato privado.

Orden `(started_at DESC, id DESC)`, el mismo del índice `ix_listen_user_started`.
El cursor codifica la pareja de la última fila entregada, así que una escucha
nueva (más reciente que el cursor) no se cuela en páginas siguientes.
"""

from __future__ import annotations

import base64
import binascii
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.errors import MeloraError

HISTORY_WINDOW = timedelta(days=30)
DEFAULT_HISTORY_LIMIT = 50
MAX_HISTORY_LIMIT = 100

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_ONE_MICROSECOND = timedelta(microseconds=1)
_CURSOR_MAX_LENGTH = 128
_CURSOR_PATTERN = re.compile(r"(?P<microseconds>[0-9]{1,20})\|(?P<id>[0-9a-f-]{36})")

_SELECT_FIRST_PAGE = text(
    "SELECT id, track_id, started_at, context_kind, context_album_id, "
    "context_artist_id, context_genre, context_playlist_id FROM listen "
    "WHERE user_id = :user_id AND started_at >= :window_start "
    "ORDER BY started_at DESC, id DESC LIMIT :limit"
)

_SELECT_AFTER_CURSOR = text(
    "SELECT id, track_id, started_at, context_kind, context_album_id, "
    "context_artist_id, context_genre, context_playlist_id FROM listen "
    "WHERE user_id = :user_id AND started_at >= :window_start "
    "AND (started_at, id) < (:cursor_started_at, :cursor_id) "
    "ORDER BY started_at DESC, id DESC LIMIT :limit"
)


class InvalidHistoryCursorError(MeloraError):
    """El cursor no es el que produjo `encode_cursor`. Entrada del cliente: 422."""


@dataclass(frozen=True, slots=True)
class HistoryListen:
    listen_id: uuid.UUID
    track_id: uuid.UUID
    started_at: datetime
    context_kind: str
    context_id: str | None


def window_start(now: datetime) -> datetime:
    """Ventana móvil de 30 × 24 h, independiente de la zona horaria (D-168)."""
    return now - HISTORY_WINDOW


def encode_cursor(started_at: datetime, listen_id: uuid.UUID) -> str:
    microseconds = (started_at - _EPOCH) // _ONE_MICROSECOND
    return base64.urlsafe_b64encode(f"{microseconds}|{listen_id}".encode("ascii")).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    if len(cursor) > _CURSOR_MAX_LENGTH:
        raise InvalidHistoryCursorError("El cursor de paginación es demasiado largo.")
    try:
        payload = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii")
    except (binascii.Error, UnicodeError, ValueError) as exc:
        raise InvalidHistoryCursorError("El cursor de paginación no es válido.") from exc
    match = _CURSOR_PATTERN.fullmatch(payload)
    if match is None:
        raise InvalidHistoryCursorError("El cursor de paginación no es válido.")
    try:
        started_at = _EPOCH + timedelta(microseconds=int(match["microseconds"]))
        listen_id = uuid.UUID(match["id"])
    except (ValueError, OverflowError) as exc:
        raise InvalidHistoryCursorError("El cursor de paginación no es válido.") from exc
    return started_at, listen_id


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
    `InvalidHistoryCursorError` antes de tocar la base si el cursor es ilegible.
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
    return [
        HistoryListen(
            listen_id=row.id,
            track_id=row.track_id,
            started_at=row.started_at,
            context_kind=row.context_kind,
            context_id=_context_id(row),
        )
        for row in result
    ]
