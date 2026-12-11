"""Lectura de la base que alimenta `derive_loved_sync_status`.

Dos consultas, ambas filtradas por usuario. La derivación en sí es pura y vive en `loved_sync_status`.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.lastfm.loved_sync_status import (
    LovedSyncInputs,
    LovedSyncStatus,
    derive_loved_sync_status,
    loved_sync_not_started,
)

SIGNAL_LOVED_INCREMENTAL = "loved_incremental"
SIGNAL_LOVED_FULL = "loved_full"

# Sin fila en `lastfm_loved_sync` no hay resultado (None). El LEFT JOIN deja a 0 todos los recuentos de un usuario sin
# ítems. `added` = ítems con `like_outcome` que no se han quitado en local. Cada predicado es del propio usuario.
_COUNTS = text(
    "SELECT sync.initial_completed_at, sync.sync_now_at, "
    "count(item.user_id) AS total, "
    "count(*) FILTER (WHERE item.like_outcome IS NOT NULL AND item.removed_locally_at IS NULL) AS added, "
    "count(*) FILTER (WHERE item.resolution_state = 'pending_resolution') AS pending, "
    "count(*) FILTER (WHERE item.resolution_state = 'needs_pick') AS needs_pick, "
    "count(*) FILTER (WHERE item.resolution_state = 'no_match') AS not_found, "
    "count(*) FILTER (WHERE item.resolution_state = 'failed') AS failed "
    "FROM lastfm_loved_sync sync "
    "LEFT JOIN lastfm_loved_item item ON item.user_id = sync.user_id "
    "WHERE sync.user_id = :user_id "
    "GROUP BY sync.user_id, sync.initial_completed_at, sync.sync_now_at"
)
# Sólo columnas con GRANT para el rol app (0048 `_SYNC_API_COLUMNS`).
_SIGNALS = text(
    "SELECT signal, last_outcome, last_success_at, failing_since FROM lastfm_signal_sync "
    "WHERE user_id = :user_id AND signal IN (:incremental_signal, :full_signal)"
)


async def read_loved_sync_inputs(
    connection: AsyncConnection, user_id: UUID, *, link_status: str, now: datetime, pro_required: bool = False
) -> LovedSyncInputs | None:
    counts = (await connection.execute(_COUNTS, {"user_id": user_id})).first()
    if counts is None:
        return None
    signal_rows = (
        await connection.execute(
            _SIGNALS,
            {"user_id": user_id, "incremental_signal": SIGNAL_LOVED_INCREMENTAL, "full_signal": SIGNAL_LOVED_FULL},
        )
    ).all()
    by_signal = {row[0]: row for row in signal_rows}
    incremental = by_signal.get(SIGNAL_LOVED_INCREMENTAL)
    full = by_signal.get(SIGNAL_LOVED_FULL)
    return LovedSyncInputs(
        total=counts[2],
        added=counts[3],
        pending=counts[4],
        needs_pick=counts[5],
        not_found=counts[6],
        failed=counts[7],
        initial_completed_at=counts[0],
        sync_now_at=counts[1],
        incremental_last_outcome=incremental[1] if incremental else None,
        incremental_last_success_at=incremental[2] if incremental else None,
        incremental_failing_since=incremental[3] if incremental else None,
        full_last_outcome=full[1] if full else None,
        link_status=link_status,
        now=now,
        pro_required=pro_required,
    )


async def read_loved_sync_status(
    connection: AsyncConnection, user_id: UUID, *, link_status: str, now: datetime, pro_required: bool = False
) -> LovedSyncStatus:
    """Estado derivado de la tarjeta: `not_started` si el usuario aún no tiene fila de sincronización."""
    inputs = await read_loved_sync_inputs(
        connection, user_id, link_status=link_status, now=now, pro_required=pro_required
    )
    return loved_sync_not_started(link_status) if inputs is None else derive_loved_sync_status(inputs)
