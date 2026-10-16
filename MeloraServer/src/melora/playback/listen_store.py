"""Inserción idempotente de escuchas (M8 S2, `0023_listen`).

Recibe una conexión y deja el `COMMIT` al llamador. El `user_id` es siempre el
de la sesión. Este módulo no registra nada: una escucha es dato privado.
"""

from __future__ import annotations

import uuid

from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.playback.models import (
    IncomingListen,
    ListenContext,
    ListenContextKind,
    ListenOutcome,
    ListenStatus,
    RejectionReason,
)

_TRACK_EXISTS = text("SELECT 1 FROM track WHERE id = :id")
_ALBUM_EXISTS = text("SELECT 1 FROM album WHERE id = :id")
_ARTIST_EXISTS = text("SELECT 1 FROM artist WHERE id = :id")

_INSERT = text(
    "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, "
    "played_ms, duration_ms, context_kind, context_album_id, context_artist_id, "
    "context_genre) "
    "VALUES (:id, :user_id, :client_listen_id, :track_id, :started_at, "
    ":played_ms, :duration_ms, :context_kind, :album_id, :artist_id, :genre) "
    "ON CONFLICT (user_id, client_listen_id) DO NOTHING "
    "RETURNING id"
)


async def _exists(connection: AsyncConnection, query: TextClause, entity_id: uuid.UUID) -> bool:
    return (await connection.execute(query, {"id": entity_id})).first() is not None


async def _resolved_context(
    connection: AsyncConnection, context: ListenContext
) -> ListenContext:
    """Un álbum o artista inexistente no rechaza la escucha: pasa a `other`."""
    if context.album_id is not None and not await _exists(
        connection, _ALBUM_EXISTS, context.album_id
    ):
        return ListenContext(ListenContextKind.OTHER)
    if context.artist_id is not None and not await _exists(
        connection, _ARTIST_EXISTS, context.artist_id
    ):
        return ListenContext(ListenContextKind.OTHER)
    return context


async def record_listen(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    listen: IncomingListen,
    context: ListenContext,
) -> ListenOutcome:
    """Guarda una escucha ya validada por `validate_listen`.

    `recorded` si es nueva, `duplicate` si `(user_id, client_listen_id)` ya
    existía, `rejected/unknown_track` si la pista no existe.
    """
    if not await _exists(connection, _TRACK_EXISTS, listen.track_id):
        return ListenOutcome(
            listen.client_listen_id, ListenStatus.REJECTED, RejectionReason.UNKNOWN_TRACK
        )
    context = await _resolved_context(connection, context)
    result = await connection.execute(
        _INSERT,
        {
            "id": uuid.uuid4(),
            "user_id": user_id,
            "client_listen_id": listen.client_listen_id,
            "track_id": listen.track_id,
            "started_at": listen.started_at,
            "played_ms": listen.played_ms,
            "duration_ms": listen.duration_ms,
            "context_kind": context.kind.value,
            "album_id": context.album_id,
            "artist_id": context.artist_id,
            "genre": context.genre,
        },
    )
    status = ListenStatus.RECORDED if result.first() is not None else ListenStatus.DUPLICATE
    return ListenOutcome(listen.client_listen_id, status)
