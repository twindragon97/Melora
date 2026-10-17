"""Lectura de los likes de pista (M10, `0027_library_saves`).

Todo va por el `user_id` de la sesión: el conteo es del solicitante y no mira la
visibilidad de la pista (m10-saves §2.2.1: son suyas, también las sin audio).
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def count_liked_tracks(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    result = await connection.execute(
        text("SELECT count(*) FROM track_like WHERE user_id = :user_id"), {"user_id": user_id}
    )
    return int(result.scalar_one())
