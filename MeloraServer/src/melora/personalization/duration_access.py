"""Proveedores de duraciones, para quien no tiene una fotografía del turno."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.lastfm.gate_store import read_gate_state
from melora.personalization.graph_provider_access import TRACK_DURATION, graph_inputs, graph_provider_access


@dataclass(frozen=True, slots=True)
class DurationProviders:
    """`readable` es de dónde leer duraciones ahora; `fetchable`, a quién se le pueden pedir."""

    readable: tuple[str, ...]
    fetchable: tuple[str, ...]


async def duration_providers(
    engine: AsyncEngine, *, lastfm_key_configured: Callable[[], bool]
) -> DurationProviders:
    """Lo mismo que `GenerationSnapshot.readable` y `.fetchable` de `TRACK_DURATION`: Last.fm sólo si se le puede pedir."""
    async with engine.connect() as connection:
        gate = await read_gate_state(connection)
    access = graph_provider_access(graph_inputs(gate, lastfm_key_configured=lastfm_key_configured()))
    return DurationProviders(
        readable=access.readable[TRACK_DURATION], fetchable=access.fetchable[TRACK_DURATION]
    )
