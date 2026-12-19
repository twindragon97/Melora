"""Lectura de las entradas del acceso a proveedores con una conexión ya abierta.

Reúne lo que `graph_inputs` necesita y no es puro: la puerta de Last.fm, la hora de la base de datos y la
salud guardada de ListenBrainz. La hora es la de la base porque es el reloj que escribió el inicio de la racha.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.lastfm.gate_store import read_gate_state
from melora.listenbrainz.state_store import failing_capabilities, read_capability_health
from melora.personalization.graph_provider_access import GraphProviderInputs, graph_inputs
from melora.platform.config import load_listenbrainz_token

_SELECT_NOW = text("SELECT now()")


def listenbrainz_token_is_configured() -> bool:
    return load_listenbrainz_token() is not None


async def read_graph_inputs(
    connection: AsyncConnection,
    *,
    lastfm_key_configured: bool,
    listenbrainz_token_configured: bool | None = None,
    skip_failing_listenbrainz: bool = True,
) -> GraphProviderInputs:
    """`skip_failing_listenbrainz=False` es sólo para el lector de ListenBrainz: pedir de nuevo lo que falla es
    la única forma de que una capacidad en fallo se recupere, porque el éxito es lo que borra la racha."""
    gate = await read_gate_state(connection)
    failing: frozenset[str] = frozenset()
    if skip_failing_listenbrainz:
        now = (await connection.execute(_SELECT_NOW)).scalar_one()
        failing = failing_capabilities((await read_capability_health(connection)).values(), now=now)
    return graph_inputs(
        gate,
        lastfm_key_configured=lastfm_key_configured,
        listenbrainz_token_configured=(
            listenbrainz_token_is_configured() if listenbrainz_token_configured is None else listenbrainz_token_configured
        ),
        listenbrainz_failing_capabilities=failing,
    )
