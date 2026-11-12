"""Lectura de lo último que midió el worker en `lastfm_cache_usage` (M24b S2b).

Solo el lado API: `melora_app` tiene `SELECT (category, bytes, measured_at)` (0048 y 0069), así que la
consulta nombra las tres columnas y nunca `*`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

_READ_USAGE = text("SELECT category, bytes, measured_at FROM lastfm_cache_usage")


@dataclass(frozen=True, slots=True)
class CacheUsageReading:
    #: Bytes por categoría; una categoría sin fila no aparece.
    by_category: dict[str, int]
    #: `max(measured_at)`; `None` si la tabla está vacía.
    measured_at: datetime | None


async def read_cache_usage(engine: AsyncEngine) -> CacheUsageReading:
    async with engine.connect() as connection:
        rows = (await connection.execute(_READ_USAGE)).all()
    return CacheUsageReading(
        by_category={row[0]: int(row[1]) for row in rows},
        measured_at=max((row[2] for row in rows), default=None),
    )
