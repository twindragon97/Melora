"""Medición del volumen de medios, compartida por la ruta de admin y la tarjeta del servidor."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class VolumeMeasurement:
    free_bytes: int
    total_bytes: int
    measured_at: str

    def as_body(self) -> dict[str, object]:
        return {
            "free_bytes": self.free_bytes,
            "total_bytes": self.total_bytes,
            "measured_at": self.measured_at,
        }


async def measure_volume(
    media_root: Path,
    disk_usage: Callable[[Path], tuple[int, int, int]],
    now: Callable[[], datetime],
) -> VolumeMeasurement:
    """Lanza `OSError` si no se puede medir; cada ruta decide cómo responder."""
    # `statvfs` es barato pero bloqueante: fuera del bucle de eventos.
    total_bytes, _used_bytes, free_bytes = await asyncio.to_thread(disk_usage, media_root)
    measured_at = now().astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return VolumeMeasurement(
        free_bytes=int(free_bytes), total_bytes=int(total_bytes), measured_at=measured_at
    )
