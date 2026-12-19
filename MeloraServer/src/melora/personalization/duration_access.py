"""Proveedores de cuyas duraciones se puede leer ahora mismo, para quien no tiene una fotografía del turno."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.gate_store import read_gate_state
from melora.personalization.graph_provider_access import TRACK_DURATION, graph_inputs, graph_provider_access


async def readable_duration_providers(
    engine: AsyncEngine, *, lastfm_key_configured: Callable[[], bool]
) -> tuple[str, ...]:
    """Lo mismo que `GenerationSnapshot.readable[TRACK_DURATION]`: Last.fm sólo si se le puede pedir."""
    async with engine.connect() as connection:
        gate = await read_gate_state(connection)
    access = graph_provider_access(graph_inputs(gate, lastfm_key_configured=lastfm_key_configured()))
    return access.readable[TRACK_DURATION]
