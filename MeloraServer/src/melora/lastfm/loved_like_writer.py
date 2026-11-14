"""Escritor del like de una loved ya resuelta (M22b S5, spec m22b-loved-sync DM-5).

Una sola transacción, **sin** `enqueue_love` (anti-bucle: no sale `track.love` hacia Last.fm) y sin la comprobación de
«pista añadible»: las loved se dan de alta sin audio y aun así se les da like. Si una comprobación falla, no se escribe
nada (ADR-0012:229). Toda sentencia lleva el `user_id` del propio ítem bloqueado (A1). No emite aviso de tiempo real:
Liked se refresca con `lastfm.loved_sync.changed` (D-318).
"""

from __future__ import annotations

import enum
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.platform.live_track import lock_live_track_id


class LikeWriteResult(enum.Enum):
    IMPORTED = "imported"
    ALREADY_LIKED = "already_liked"
    NOT_APPLICABLE = "not_applicable"
    ABORTED_SIGNAL_GONE = "aborted_signal_gone"
    ABORTED_UNLINKED = "aborted_unlinked"


#: Resultados que cambian la tarjeta de loved del usuario (R44); NOT_APPLICABLE y ABORTED_UNLINKED no.
RESULTS_THAT_CHANGE_CARD = frozenset(
    {LikeWriteResult.IMPORTED, LikeWriteResult.ALREADY_LIKED, LikeWriteResult.ABORTED_SIGNAL_GONE}
)


_LOCK_ITEM = text(
    "SELECT track_id, artist_name, title, loved_at FROM lastfm_loved_item "
    "WHERE user_id = :user_id AND artist_key = :artist_key AND title_key = :title_key "
    "AND resolution_state = 'resolved' AND like_outcome IS NULL FOR UPDATE"
)
_SIGNAL_EXISTS = text(
    "SELECT 1 FROM personalization_signal WHERE user_id = :user_id AND kind = 'loved' "
    "AND artist_key = :artist_key AND title_key = :title_key"
)
_LINK_STATUS = text("SELECT status FROM lastfm_link WHERE user_id = :user_id FOR SHARE")
# `liked_at` es la fecha del love (D-314.5), no la de ahora: por eso no se usa `put_like`.
_INSERT_LIKE = text(
    "INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:user_id, :track_id, COALESCE(:loved_at, now())) "
    "ON CONFLICT DO NOTHING RETURNING track_id"
)
_UPSERT_LOVE_SENT = text(
    "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) "
    "VALUES (:user_id, :track_id, :artist, :track, now()) "
    "ON CONFLICT (user_id, track_id) DO UPDATE SET artist = EXCLUDED.artist, track = EXCLUDED.track"
)
_SET_OUTCOME = text(
    "UPDATE lastfm_loved_item SET like_outcome = :like_outcome, track_id = :track_id, updated_at = now() "
    "WHERE user_id = :user_id AND artist_key = :artist_key AND title_key = :title_key"
)


class LovedLikeWriter:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def apply_like(self, user_id: UUID, artist_key: str, title_key: str) -> LikeWriteResult:
        key = {"user_id": user_id, "artist_key": artist_key, "title_key": title_key}
        async with self._engine.begin() as connection:
            # Vínculo primero: serializa con desvincular/cambio de cuenta (que lo bloquean y luego purgan), mismo
            # orden vínculo -> ítem que `signal_purge`.
            link = (await connection.execute(_LINK_STATUS, {"user_id": user_id})).first()
            if link is None or link[0] != "linked":
                return LikeWriteResult.ABORTED_UNLINKED
            item = (await connection.execute(_LOCK_ITEM, key)).first()
            if item is None:
                return LikeWriteResult.NOT_APPLICABLE
            if (await connection.execute(_SIGNAL_EXISTS, key)).first() is None:
                return LikeWriteResult.ABORTED_SIGNAL_GONE
            # M24d §4.6: con bloqueo; el `SELECT` normal no esperaba al merge.
            track_id = await lock_live_track_id(connection, item.track_id)
            inserted = await connection.execute(
                _INSERT_LIKE, {"user_id": user_id, "track_id": track_id, "loved_at": item.loved_at}
            )
            result = LikeWriteResult.IMPORTED if inserted.first() is not None else LikeWriteResult.ALREADY_LIKED
            await connection.execute(
                _UPSERT_LOVE_SENT,
                {"user_id": user_id, "track_id": track_id, "artist": item.artist_name, "track": item.title},
            )
            await connection.execute(
                _SET_OUTCOME, {**key, "like_outcome": result.value, "track_id": track_id}
            )
            return result
