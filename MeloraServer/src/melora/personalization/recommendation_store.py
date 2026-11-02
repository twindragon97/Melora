"""SQL de las superficies de recomendación (M23b S13a, spec m23b-generation §3.8). Por ahora, las Quick picks.

Se escribe en `recommendation_set` y `recommendation_item` con la misma guarda del vínculo que el publicador de
mixes: `lastfm_link FOR SHARE` con la `username_key` con la que empezó el turno. Si ya no casa, no se escribe nada.
Sin registros: nada de aquí debe salir a un log.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.personalization_notify import SCOPE_MIXES, notify_mixes_invalidated
from melora.lastfm.signal_store import LinkGuard
from melora.personalization.quick_picks import QUICK_PICKS_MIN, QUICK_PICKS_SIZE

SURFACE_QUICK_PICKS = "quick_picks"

_LOCK_LINK = text(
    "SELECT 1 FROM lastfm_link WHERE user_id = :user_id AND status = 'linked' "
    "AND lastfm_username_key = :username_key FOR SHARE"
)
_DELETE_SET = text("DELETE FROM recommendation_set WHERE user_id = :user_id AND surface = :surface")
_INSERT_SET = text(
    "INSERT INTO recommendation_set (user_id, surface, generated_at) VALUES (:user_id, :surface, now())"
)
_INSERT_ITEMS = text(
    "INSERT INTO recommendation_item (user_id, surface, position, track_id) "
    "SELECT :user_id, :surface, u.n - 1, u.track_id "
    "FROM unnest(CAST(:track_ids AS uuid[])) WITH ORDINALITY AS u(track_id, n)"
)
_PREVIOUS = text(
    "SELECT track_id FROM recommendation_item WHERE user_id = :user_id AND surface = :surface ORDER BY position"
)
_WITH_AUDIO = text("SELECT DISTINCT track_id FROM track_asset WHERE track_id = ANY(CAST(:track_ids AS uuid[]))")


class PostgresRecommendationStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def save_quick_picks(self, guard: LinkGuard, track_ids: Sequence[uuid.UUID]) -> bool:
        """Reemplaza el conjunto anterior; con menos de `QUICK_PICKS_MIN` lo borra. `False` si la guarda cambió."""
        tracks = list(dict.fromkeys(track_ids))[:QUICK_PICKS_SIZE]
        params = {"user_id": guard.user_id, "surface": SURFACE_QUICK_PICKS}
        async with self._engine.begin() as connection:
            row = await connection.execute(
                _LOCK_LINK, {"user_id": guard.user_id, "username_key": guard.username_key}
            )
            if row.first() is None:
                return False
            await connection.execute(_DELETE_SET, params)
            if len(tracks) >= QUICK_PICKS_MIN:
                await connection.execute(_INSERT_SET, params)
                await connection.execute(_INSERT_ITEMS, {**params, "track_ids": tracks})
            await notify_mixes_invalidated(connection, guard.user_id, SCOPE_MIXES)
            return True

    async def previous_quick_picks(self, user_id: uuid.UUID) -> tuple[uuid.UUID, ...]:
        async with self._engine.connect() as connection:
            rows = await connection.execute(_PREVIOUS, {"user_id": user_id, "surface": SURFACE_QUICK_PICKS})
            return tuple(rows.scalars().all())

    async def tracks_with_audio(self, track_ids: Collection[uuid.UUID]) -> frozenset[uuid.UUID]:
        if not track_ids:
            return frozenset()
        async with self._engine.connect() as connection:
            rows = await connection.execute(_WITH_AUDIO, {"track_ids": list(track_ids)})
            return frozenset(rows.scalars().all())
