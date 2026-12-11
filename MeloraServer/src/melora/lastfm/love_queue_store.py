"""SQL de la cola de love: turno, reclamar, aplicar, barrer y purgar.

Qué hacer con cada respuesta lo decide `love_outcome.py`; aquí sólo se escribe. Se usa con el motor
del worker. La `sk` sale cifrada y se descifra fuera de la transacción. Toda escritura de aplicar
lleva `AND version = :version`: si el usuario cambió de idea durante la llamada, un *upsert* ya dejó la
fila en `pending` con otra versión y esta respuesta no la toca. Nada de lo que se registra incluye
nombres ni la `sk`.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.love_outcome import LoveFate, LovePlan

logger = logging.getLogger(__name__)

SENDING_RECOVERY_SECONDS = 120
_MAX_SKIPPED_PER_CLAIM = 50  # unlove sin rastro que se borran sin llamada antes de rendirse
_NIL_USER = uuid.UUID(int=0)

_NEXT_USER_WITH_TURN = text(
    "SELECT l.user_id FROM lastfm_link l "
    "WHERE l.status = 'linked' AND EXISTS ("
    "  SELECT 1 FROM lastfm_love_queue q WHERE q.user_id = l.user_id "
    "  AND q.state = 'pending' AND q.next_attempt_at <= now()) "
    "ORDER BY (l.user_id <= :after), l.user_id LIMIT 1"
)
_LOCK_LINK = text(
    "SELECT linked_at, session_key_ciphertext, session_key_key_version, now() AS claim "
    "FROM lastfm_link WHERE user_id = :user_id AND status = 'linked' FOR NO KEY UPDATE SKIP LOCKED"
)
# Mientras Last.fm exige Pro los love/unlove quedan retenidos: no caducan, para no perder el estado final.
_NOT_PRO_REQUIRED = (
    "AND NOT EXISTS (SELECT 1 FROM lastfm_instance_state WHERE id = 1 AND pro_required_since IS NOT NULL)"
)
_DELETE_EXPIRED = text(
    "DELETE FROM lastfm_love_queue WHERE user_id = :user_id AND state = 'pending' "
    "AND now() - created_at > make_interval(secs => CAST(:window_seconds AS double precision)) "
    + _NOT_PRO_REQUIRED
)
_SELECT_CANDIDATE = text(
    "SELECT track_id, action, artist, track, attempts, version FROM lastfm_love_queue "
    "WHERE user_id = :user_id AND state = 'pending' AND next_attempt_at <= now() "
    "ORDER BY next_attempt_at, created_at, track_id LIMIT 1 FOR UPDATE SKIP LOCKED"
)
_SELECT_SENT = text(
    "SELECT artist, track FROM lastfm_love_sent WHERE user_id = :user_id AND track_id = :track_id"
)
# El rol worker no tiene `UPDATE` sobre `lastfm_love_sent` (0045): el *upsert* es borrar e insertar
# en la misma transacción.
_INSERT_SENT = text(
    "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) "
    "VALUES (:user_id, :track_id, :artist, :track, now())"
)
_MARK_SENDING = text(
    "UPDATE lastfm_love_queue SET state = 'sending', claimed_at = :claim "
    "WHERE user_id = :user_id AND track_id = :track_id AND version = :version"
)
_DELETE_PENDING_ROW = text(
    "DELETE FROM lastfm_love_queue "
    "WHERE user_id = :user_id AND track_id = :track_id AND version = :version"
)
# `version` no basta: una fila nueva tras desvincular y revincular también nace en la 1, y una
# respuesta tardía la borraría. `claimed_at` identifica el reclamo, como en el outbox.
_DELETE_SENDING_ROW = text(
    "DELETE FROM lastfm_love_queue "
    "WHERE user_id = :user_id AND track_id = :track_id AND version = :version "
    "AND state = 'sending' AND claimed_at = :claim"
)
_REQUEUE = text(
    "UPDATE lastfm_love_queue SET state = 'pending', claimed_at = NULL, attempts = :attempts, "
    "next_attempt_at = :next_attempt_at "
    "WHERE user_id = :user_id AND track_id = :track_id AND version = :version AND state = 'sending' "
    "AND claimed_at = :claim"
)
_DELETE_SENT = text("DELETE FROM lastfm_love_sent WHERE user_id = :user_id AND track_id = :track_id")
_SWEEP_SENDING = text(
    "UPDATE lastfm_love_queue SET state = 'pending', claimed_at = NULL, attempts = attempts + 1 "
    "WHERE state = 'sending' "
    "AND claimed_at < now() - make_interval(secs => CAST(:recovery_seconds AS double precision))"
)
_EXPIRE_BY_WINDOW = text(
    "DELETE FROM lastfm_love_queue WHERE (user_id, track_id) IN ("
    "  SELECT user_id, track_id FROM lastfm_love_queue WHERE state = 'pending' "
    "  AND now() - created_at > make_interval(secs => CAST(:window_seconds AS double precision)) "
    "  " + _NOT_PRO_REQUIRED + " "
    "  ORDER BY created_at LIMIT :batch_size FOR UPDATE SKIP LOCKED"
    ") RETURNING action"
)


@dataclass(frozen=True)
class ClaimedLove:
    user_id: uuid.UUID
    track_id: uuid.UUID
    action: str  # "love" | "unlove"
    artist: str
    track: str
    attempts: int
    version: int
    claim: datetime
    linked_at: datetime
    session_key_ciphertext: bytes
    session_key_key_version: int


class LoveQueueStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def next_user_with_turn(self, after: uuid.UUID | None = None) -> uuid.UUID | None:
        async with self._engine.connect() as connection:
            result = await connection.execute(_NEXT_USER_WITH_TURN, {"after": after or _NIL_USER})
            return result.scalar_one_or_none()

    async def claim_next(self, user_id: uuid.UUID, *, window: timedelta) -> ClaimedLove | None:
        """Descarta lo caducado y reclama una fila; `None` si no queda nada que enviar.

        Un `unlove` sin fila en `lastfm_love_sent` se borra sin llamada y se pasa a la siguiente:
        es lo que hace que like y unlike seguidos no salgan.
        """
        async with self._engine.begin() as connection:
            link = (await connection.execute(_LOCK_LINK, {"user_id": user_id})).mappings().first()
            if link is None:
                return None
            expired = await connection.execute(
                _DELETE_EXPIRED, {"user_id": user_id, "window_seconds": window.total_seconds()}
            )
            if expired.rowcount > 0:
                logger.info("love.expired user=%s rows=%d", user_id, expired.rowcount)
            for _ in range(_MAX_SKIPPED_PER_CLAIM):
                row = (await connection.execute(_SELECT_CANDIDATE, {"user_id": user_id})).mappings().first()
                if row is None:
                    return None
                key = {"user_id": user_id, "track_id": row["track_id"]}
                if row["action"] == "love":
                    artist, track = row["artist"], row["track"]
                    await connection.execute(_DELETE_SENT, key)
                    await connection.execute(_INSERT_SENT, {**key, "artist": artist, "track": track})
                else:
                    sent = (await connection.execute(_SELECT_SENT, key)).first()
                    if sent is None:
                        await connection.execute(_DELETE_PENDING_ROW, {**key, "version": row["version"]})
                        continue
                    artist, track = sent.artist, sent.track
                await connection.execute(
                    _MARK_SENDING, {**key, "version": row["version"], "claim": link["claim"]}
                )
                return ClaimedLove(
                    user_id=user_id,
                    track_id=row["track_id"],
                    action=row["action"],
                    artist=artist,
                    track=track,
                    attempts=row["attempts"],
                    version=row["version"],
                    claim=link["claim"],
                    linked_at=link["linked_at"],
                    session_key_ciphertext=bytes(link["session_key_ciphertext"]),
                    session_key_key_version=link["session_key_key_version"],
                )
        return None

    async def apply_plan(self, love: ClaimedLove, plan: LovePlan) -> bool:
        """Escribe el plan si la versión sigue siendo la reclamada; `True` si tocó la fila."""
        key = {"user_id": love.user_id, "track_id": love.track_id}
        async with self._engine.begin() as connection:
            if plan.fate is LoveFate.REQUEUE:
                result = await connection.execute(
                    _REQUEUE,
                    {
                        **key,
                        "version": love.version,
                        "claim": love.claim,
                        "attempts": plan.attempts,
                        "next_attempt_at": plan.next_attempt_at,
                    },
                )
                return result.rowcount > 0
            result = await connection.execute(
                _DELETE_SENDING_ROW, {**key, "version": love.version, "claim": love.claim}
            )
            if result.rowcount == 0:
                return False
            if _clears_sent(love.action, plan.fate):
                await connection.execute(_DELETE_SENT, key)
            return True

    async def sweep_stale_sending(self, *, recovery_seconds: int = SENDING_RECOVERY_SECONDS) -> int:
        """`sending` caducadas a `pending` con un intento más: repetir un love es inocuo."""
        async with self._engine.begin() as connection:
            result = await connection.execute(_SWEEP_SENDING, {"recovery_seconds": recovery_seconds})
            return result.rowcount

    async def expire_by_window(self, *, window: timedelta, batch_size: int) -> dict[str, int]:
        """Un lote de `pending` fuera de ventana, borrado; cuenta por acción."""
        async with self._engine.begin() as connection:
            result = await connection.execute(
                _EXPIRE_BY_WINDOW, {"window_seconds": window.total_seconds(), "batch_size": batch_size}
            )
            actions = [row[0] for row in result.all()]
        counts: dict[str, int] = {}
        for action in actions:
            counts[action] = counts.get(action, 0) + 1
        return counts


def _clears_sent(action: str, fate: LoveFate) -> bool:
    if fate is LoveFate.DELIVERED:
        return action == "unlove"
    if fate is LoveFate.REJECTED:
        return action == "love"
    return False
