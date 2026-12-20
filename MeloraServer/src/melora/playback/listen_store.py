"""Inserción idempotente de escuchas (tabla de `0023_listen`).

Recibe una conexión y deja el `COMMIT` al llamador. El `user_id` es siempre el
de la sesión. Este módulo no registra nada: una escucha es dato privado.
"""

from __future__ import annotations

import uuid

from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.data.advisory_lock import try_acquire_personalization_locks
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
_PLAYLIST_OWNED = text("SELECT 1 FROM playlist WHERE id = :id AND user_id = :user_id")

_INSERT = text(
    "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, "
    "played_ms, duration_ms, context_kind, context_album_id, context_artist_id, "
    "context_genre, context_playlist_id, context_external_album_browse_id, "
    "context_external_album_title) "
    "VALUES (:id, :user_id, :client_listen_id, :track_id, :started_at, "
    ":played_ms, :duration_ms, :context_kind, :album_id, :artist_id, :genre, :playlist_id, "
    ":external_album_browse_id, :external_album_title) "
    "ON CONFLICT (user_id, client_listen_id) DO NOTHING "
    "RETURNING id"
)


# El rol de la API sólo puede leer `user_id` y `published_state` de la fila de readiness, y sólo escribir
# `next_eval_at`; por eso el filtro usa el estado publicado y no tiene la guarda de «plazo lejano».
# Sin fila de readiness no toca nada: nunca la crea.
_BRING_READINESS_FORWARD = text(
    "UPDATE personalization_readiness SET next_eval_at = now() "
    "WHERE user_id = :user_id AND published_state <> 'ready'"
)


async def _bring_readiness_forward(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    """Una escucha nueva adelanta la evaluación de un usuario que aún no está listo.

    Sin esto, una cuenta recién creada esperaría hasta seis horas para ver sus mixes tras escuchar sus
    primeras canciones. Las claves de personalización se toman sin esperar: la transacción ya tiene
    la escucha insertada (FK sobre `app_user`) y esperar una clave con ella tomada puede cerrar un
    ciclo con el borrado de la cuenta. Si no se consiguen, la escucha se guarda igual y la evaluación
    llega en su turno normal.
    """
    if await try_acquire_personalization_locks(connection, user_id):
        await connection.execute(_BRING_READINESS_FORWARD, {"user_id": user_id})


async def _exists(connection: AsyncConnection, query: TextClause, entity_id: uuid.UUID) -> bool:
    return (await connection.execute(query, {"id": entity_id})).first() is not None


async def _resolved_context(
    connection: AsyncConnection, user_id: uuid.UUID, context: ListenContext
) -> ListenContext:
    """Un álbum, artista o playlist inexistente no rechaza la escucha: pasa a `other`.

    La playlist ha de ser del propio usuario (borrada o no: puede borrarse
    mientras suena). Una ajena se trata igual que una inexistente, para no
    revelar que existe.
    """
    if context.playlist_id is not None:
        owned = await connection.execute(
            _PLAYLIST_OWNED, {"id": context.playlist_id, "user_id": user_id}
        )
        if owned.first() is None:
            return ListenContext(ListenContextKind.OTHER)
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
    context = await _resolved_context(connection, user_id, context)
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
            "playlist_id": context.playlist_id,
            "external_album_browse_id": context.external_album_browse_id,
            "external_album_title": context.external_album_title,
        },
    )
    inserted = result.first()
    if inserted is None:
        return ListenOutcome(listen.client_listen_id, ListenStatus.DUPLICATE)
    await _bring_readiness_forward(connection, user_id)
    return ListenOutcome(listen.client_listen_id, ListenStatus.RECORDED, listen_id=inserted.id)
