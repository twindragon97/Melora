"""Encolar loves y unloves en `lastfm_love_queue` (M22 S11a, spec m22 §6, DM-14, ADR-0034 punto 4).

Las llaman las rutas de like, solo cuando `put_like`/`delete_like` cambiaron algo y dentro
de su misma transaccion: un fallo aqui revierte el like. No se captura ninguna excepcion y
nada de lo que pasa por aqui se registra: los nombres de pista son actividad privada.

`FOR SHARE` del vinculo serializa con el `DELETE` de desvincular (DM-15). Cualquier fila de
vinculo cuenta, tambien `auth_error`; sin vinculo no se encola nada.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.live_track import lock_live_track_id

_SELECT_LINK_FOR_SHARE = text("SELECT 1 FROM lastfm_link WHERE user_id = :user_id FOR SHARE")
# Titulo visible y artista principal, como `scrobble_enqueue._SELECT_NAMES`.
_SELECT_NAMES = text(
    "SELECT t.title, ar.name AS artist "
    "FROM track t JOIN artist ar ON ar.id = t.primary_artist_id WHERE t.id = :track_id"
)
# D-294.1: un unlike solo se encola si Last.fm pudo llegar a tener el love.
_SELECT_HAS_LOVE_TRACE = text(
    "SELECT EXISTS (SELECT 1 FROM lastfm_love_sent WHERE user_id = :user_id "
    "AND track_id = :track_id) OR EXISTS (SELECT 1 FROM lastfm_love_queue "
    "WHERE user_id = :user_id AND track_id = :track_id)"
)
# Ultima intencion por (usuario, pista): `version + 1` hace que un worker con la version
# anterior reclamada no borre esta fila al aplicar su respuesta (spec §6).
_UPSERT_INTENT = text(
    "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track) "
    "VALUES (:user_id, :track_id, :action, :artist, :track) "
    "ON CONFLICT (user_id, track_id) DO UPDATE SET "
    "action = EXCLUDED.action, artist = EXCLUDED.artist, track = EXCLUDED.track, "
    "state = 'pending', attempts = 0, next_attempt_at = now(), claimed_at = NULL, "
    "version = lastfm_love_queue.version + 1, created_at = now()"
)


async def enqueue_love(connection: AsyncConnection, user_id: uuid.UUID, track_id: uuid.UUID) -> bool:
    """Encola un love con los nombres actuales; `True` si hubo `INSERT`/`UPDATE`."""
    if not await _is_linked(connection, user_id):
        return False
    # M24d §4.6: la cola se escribe sobre la pista viva, bloqueada en la transacción del like.
    track_id = await lock_live_track_id(connection, track_id)
    names = (await connection.execute(_SELECT_NAMES, {"track_id": track_id})).first()
    if names is None:
        return False
    await _upsert(connection, user_id, track_id, "love", names.artist, names.title)
    return True


async def enqueue_unlove(
    connection: AsyncConnection, user_id: uuid.UUID, track_id: uuid.UUID
) -> bool:
    """Encola un unlove solo si hay rastro de un love (en `sent` o en la cola)."""
    if not await _is_linked(connection, user_id):
        return False
    track_id = await lock_live_track_id(connection, track_id)
    params = {"user_id": user_id, "track_id": track_id}
    if not (await connection.execute(_SELECT_HAS_LOVE_TRACE, params)).scalar_one():
        return False
    await _upsert(connection, user_id, track_id, "unlove", None, None)
    return True


async def _is_linked(connection: AsyncConnection, user_id: uuid.UUID) -> bool:
    row = (await connection.execute(_SELECT_LINK_FOR_SHARE, {"user_id": user_id})).first()
    if row is None:
        # READ COMMITTED: si esperaba al `FOR UPDATE` de `complete` (revincular), despierta sin ver
        # la fila nueva; una sentencia nueva sí la ve.
        row = (await connection.execute(_SELECT_LINK_FOR_SHARE, {"user_id": user_id})).first()
    return row is not None


async def _upsert(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    track_id: uuid.UUID,
    action: str,
    artist: str | None,
    track: str | None,
) -> None:
    await connection.execute(
        _UPSERT_INTENT,
        {
            "user_id": user_id,
            "track_id": track_id,
            "action": action,
            "artist": artist,
            "track": track,
        },
    )
