"""Encolar escuchas en `scrobble_outbox` (M22 S5, ADR-0034 punto 4, spec §8, DM-5, DM-20).

Se llama desde `POST /me/listens`, en la misma transacción que la escucha: un fallo de la
base hace caer las dos y la cola del cliente reenvía. Aquí no se captura ninguna excepción.
Nada de lo que pasa por aquí se registra en logs: los nombres de pista son actividad privada.

`FOR SHARE` del vínculo la primera vez que hace falta; el bloqueo dura hasta el `COMMIT`, así
que su resultado vale para todo el lote y serializa con el `DELETE` de desvincular (DM-15).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.playback.models import IncomingListen, ListenOutcome, ListenStatus

# Cualquier fila de vínculo cuenta, también `auth_error` (ADR §4: la escucha no se pierde).
_SELECT_LINK_FOR_SHARE = text(
    "SELECT linked_at FROM lastfm_link WHERE user_id = :user_id FOR SHARE"
)
# Título visible, artista principal y álbum de la fila o ninguno (D-293.15). El álbum se
# elige igual que `interfaces/http/local_track_metadata.py`, que es lo que pintan las filas.
_SELECT_NAMES = text(
    "SELECT t.title, ar.name AS artist, ("
    "SELECT al.title FROM album_track at2 JOIN album al ON al.id = at2.album_id "
    "WHERE at2.track_id = t.id ORDER BY al.release_date ASC NULLS LAST, al.id ASC LIMIT 1"
    ") AS album "
    "FROM track t JOIN artist ar ON ar.id = t.primary_artist_id WHERE t.id = :track_id"
)
# DM-5: la pausa vigente del usuario es la mayor `next_attempt_at` futura de sus `pending`.
# NULL si no hay pausa.
_SELECT_PAUSE_UNTIL = text(
    "SELECT max(next_attempt_at) FROM scrobble_outbox "
    "WHERE user_id = :user_id AND state = 'pending' AND next_attempt_at > now()"
)
# `ON CONFLICT`: `listen_id` es único; un reenvío que llegase aquí no duplica la fila.
_INSERT_OUTBOX = text(
    "INSERT INTO scrobble_outbox "
    "(id, user_id, listen_id, artist, track, album, duration_s, timestamp_utc, next_attempt_at) "
    "VALUES (:id, :user_id, :listen_id, :artist, :track, :album, :duration_s, :timestamp_utc, "
    "COALESCE(:next_attempt_at, now())) "
    "ON CONFLICT (listen_id) DO NOTHING"
)


class ScrobbleEnqueuer:
    """Encola las escuchas de una petición; se crea dentro de su transacción."""

    def __init__(
        self,
        connection: AsyncConnection,
        user_id: uuid.UUID,
        now: datetime,
        window_days: int,
    ) -> None:
        self._connection = connection
        self._user_id = user_id
        self._oldest_enqueueable = now - timedelta(days=window_days)
        self._link_read = False
        self._linked_at: datetime | None = None

    async def enqueue(self, listen: IncomingListen, outcome: ListenOutcome) -> bool:
        """Encola la escucha si procede; `True` si lo intentó (hubo `INSERT`)."""
        if outcome.status is not ListenStatus.RECORDED or outcome.listen_id is None:
            return False
        if listen.started_at < self._oldest_enqueueable:
            return False
        linked_at = await self._linked_at_of_user()
        if linked_at is None or listen.started_at < linked_at:
            return False
        names = (
            await self._connection.execute(_SELECT_NAMES, {"track_id": listen.track_id})
        ).first()
        if names is None:
            return False
        pause_until = (
            await self._connection.execute(_SELECT_PAUSE_UNTIL, {"user_id": self._user_id})
        ).scalar()
        await self._connection.execute(
            _INSERT_OUTBOX,
            {
                "id": uuid.uuid4(),
                "user_id": self._user_id,
                "listen_id": outcome.listen_id,
                "artist": names.artist,
                "track": names.title,
                "album": names.album,
                # `duration_s > 0` en la tabla: menos de un segundo es «sin duración».
                "duration_s": listen.duration_ms // 1000 or None,
                "timestamp_utc": listen.started_at,
                "next_attempt_at": pause_until,
            },
        )
        return True

    async def _linked_at_of_user(self) -> datetime | None:
        if not self._link_read:
            row = (
                await self._connection.execute(
                    _SELECT_LINK_FOR_SHARE, {"user_id": self._user_id}
                )
            ).first()
            if row is None:
                # READ COMMITTED: un `FOR SHARE` que esperaba al `FOR UPDATE` de `complete` despierta,
                # encuentra borrada la fila vieja y no ve la nueva. Una sentencia nueva sí la ve.
                row = (
                    await self._connection.execute(
                        _SELECT_LINK_FOR_SHARE, {"user_id": self._user_id}
                    )
                ).first()
            self._linked_at = row.linked_at if row is not None else None
            self._link_read = True
        return self._linked_at
