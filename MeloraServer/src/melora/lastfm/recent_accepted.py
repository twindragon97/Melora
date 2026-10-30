"""Últimas escuchas aceptadas por Last.fm de un usuario (M22 S12b, spec `m22-scrobbling.md` §2.2).

Las lápidas `accepted` no llevan nombres a propósito, así que la pista sale de
`listen_id -> listen.track_id`, siguiendo `merged_into_id` hasta la superviviente.
`scrobble_outbox.listen_id` no tiene FK a `listen`: una escucha borrada simplemente no aparece.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

RECENT_ACCEPTED_LIMIT = 3
#: Techo de saltos al seguir `merged_into_id` (mismo criterio que `acquisition/store.py`).
_MAX_MERGE_HOPS = 16

_LINKED_SQL = text("SELECT 1 FROM lastfm_link WHERE user_id = :user_id")

# `user_id` filtra la lápida y también la escucha: una fila ajena nunca entra por `listen_id`.
_RECENT_SQL = text(
    """
    WITH RECURSIVE recent AS (
        SELECT id, listen_id, timestamp_utc
        FROM scrobble_outbox
        WHERE user_id = :user_id AND state = 'accepted'
        ORDER BY timestamp_utc DESC, id DESC
        LIMIT :limit
    ), chain AS (
        SELECT r.id AS outbox_id, r.listen_id, r.timestamp_utc,
               t.id AS track_id, t.merged_into_id, 0 AS hops
        FROM recent r
        JOIN listen l ON l.id = r.listen_id AND l.user_id = :user_id
        JOIN track t ON t.id = l.track_id
        UNION ALL
        SELECT c.outbox_id, c.listen_id, c.timestamp_utc, t.id, t.merged_into_id, c.hops + 1
        FROM chain c
        JOIN track t ON t.id = c.merged_into_id
        WHERE c.hops < :max_hops
    )
    SELECT listen_id, timestamp_utc, track_id
    FROM chain
    WHERE merged_into_id IS NULL
    ORDER BY timestamp_utc DESC, outbox_id DESC
    """
)


@dataclass(frozen=True)
class RecentAcceptedListen:
    listen_id: UUID
    played_at: datetime
    track_id: UUID


async def list_recent_accepted(
    connection: AsyncConnection, user_id: UUID
) -> list[RecentAcceptedListen]:
    """Vacío si el usuario no tiene vínculo (ni siquiera `auth_error` lo quita) o no hay ninguna."""
    if (await connection.execute(_LINKED_SQL, {"user_id": user_id})).first() is None:
        return []
    rows = await connection.execute(
        _RECENT_SQL,
        {"user_id": user_id, "limit": RECENT_ACCEPTED_LIMIT, "max_hops": _MAX_MERGE_HOPS},
    )
    return [
        RecentAcceptedListen(listen_id=row.listen_id, played_at=row.timestamp_utc, track_id=row.track_id)
        for row in rows
    ]
