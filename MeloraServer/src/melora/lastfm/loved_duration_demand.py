"""Duraciones que piden los loved que esperan una (M22b S4f-2, spec m22b-s4-resolution §9.1-§9.2, D-317).

«Esperando duración» es la columna `awaiting_duration_since` (migración 0049), no la heurística de `not_before`.
Una fila de duración vigente, incluso con duración nula (Last.fm no la tiene), es la respuesta y no se vuelve a pedir.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.personalization.duration_demand import DurationRequest
from melora.personalization.profile import TrackKey

LOVED_DURATION_BATCH = 50

# Lo comparte el claim de S4f-3 para que selección y claim no diverjan. Alias `item`, parámetro `:normalizer_version`.
LOVED_AWAITING_DURATION_SQL = (
    "item.resolution_state = 'pending_resolution' AND item.awaiting_duration_since IS NOT NULL "
    "AND item.normalizer_version = :normalizer_version "
    "AND NOT EXISTS (SELECT 1 FROM lastfm_track_duration duration WHERE duration.artist_key = item.artist_key "
    "AND duration.title_key = item.title_key AND duration.normalizer_version = :normalizer_version "
    "AND duration.expires_at > now())"
)

_WANTED = text(
    "SELECT item.artist_key, item.title_key, item.artist_name, item.title "
    "FROM lastfm_loved_item item "
    "WHERE item.user_id = :user_id AND " + LOVED_AWAITING_DURATION_SQL + " "
    "ORDER BY CASE WHEN item.resolution_class = 'loved_incremental' THEN 0 ELSE 1 END, "
    "item.first_seen_at, item.artist_key, item.title_key "
    "LIMIT :limit"
)


def merge_duration_requests(
    mixes: Sequence[DurationRequest], loved: Sequence[DurationRequest]
) -> tuple[DurationRequest, ...]:
    """Primero las de mixes, después las loved, cada una en su orden; gana la primera aparición de una clave."""
    merged: dict[TrackKey, DurationRequest] = {}
    for request in (*mixes, *loved):
        merged.setdefault(request.key, request)
    return tuple(merged.values())


async def wanted_durations_with_loved(
    user_id: uuid.UUID, *, mixes: Callable[[uuid.UUID], Awaitable[Sequence[DurationRequest]]], loved_store: LovedDurationDemandStore
) -> tuple[DurationRequest, ...]:
    """Demanda de duraciones de mixes y de loved para el mismo usuario; las de mixes van primero."""
    return merge_duration_requests(await mixes(user_id), await loved_store.wanted(user_id))


class LovedDurationDemandStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def wanted(self, user_id: uuid.UUID) -> tuple[DurationRequest, ...]:
        params = {"user_id": user_id, "normalizer_version": NORMALIZER_VERSION, "limit": LOVED_DURATION_BATCH}
        async with self._engine.connect() as connection:
            result = await connection.execute(_WANTED, params)
            rows = result.all()
        return tuple(
            DurationRequest(key=(row[0], row[1]), artist_name=row[2], title=row[3]) for row in rows
        )
