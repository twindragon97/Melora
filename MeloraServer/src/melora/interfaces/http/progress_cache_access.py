"""Acceso de las rutas a la caché de progreso de `app.state.realtime` (M19 S7a2)."""

from __future__ import annotations

from fastapi import Request

from melora.realtime.progress_cache import ProgressCache


def progress_cache_of(request: Request) -> ProgressCache | None:
    """La caché de progreso del proceso, o `None` si la app no montó tiempo real
    (entonces las filas sólo llevan lo persistido)."""
    realtime = getattr(request.app.state, "realtime", None)
    return None if realtime is None else realtime.progress_cache
