"""Qué duraciones hay que pedir a Last.fm para un usuario (M23b S3c-1, ADR-0036 punto 14, DM-59 a DM-62).

Las pide el bucle de señales, nunca el generador. Sólo se calcula para usuarios con demanda distinta de `none`.
Reutiliza `prepare_turn`, o sea la misma cola que verá el turno, y descarta las pistas que ya tienen duración vigente
(`NoDuration` ya está en `decided`, así que no llega a la cola). Un candidato sin nombre tampoco llega a la cola.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from melora.personalization.candidate_memory import Unqueried
from melora.personalization.generation_state_store import DEMAND_NONE
from melora.personalization.generation_turn import load_snapshot, prepare_turn
from melora.personalization.profile import TrackKey
from melora.personalization.radio_on_demand import effective_demand
from melora.personalization.turn_queue import wanted_track_durations


@dataclass(frozen=True, slots=True)
class DurationRequest:
    key: TrackKey
    artist_name: str
    title: str


async def discovery_pool_for(user_id: uuid.UUID, *, state_store, profile_store, snapshot_store) -> tuple[tuple[str, str], ...]:
    """`(artist_key, nombre)` del pool de Discovery de un usuario con demanda; sin demanda, nada y sin leer más.

    Comparte con `prepare_turn` la carga de perfil y fotografía (`load_snapshot`) pero no el plan ni la memoria: el
    pool sólo necesita la fotografía, y las duraciones se calculan después, cuando ya existen estos `top_tracks`.
    """
    state = await state_store.read_state(user_id)
    _, snapshot = await load_snapshot(user_id, profile_store=profile_store, snapshot_store=snapshot_store)
    # La demanda efectiva, no la guardada: una radio `on_demand` sin construir la vuelve `filling` (S10).
    if effective_demand(state.demand, snapshot.progress) == DEMAND_NONE:
        return ()
    return snapshot.discovery_pool


async def wanted_durations_for(
    user_id: uuid.UUID,
    *,
    state_store,
    profile_store,
    snapshot_store,
    memory_store,
    clock=lambda: datetime.now(UTC),
) -> tuple[DurationRequest, ...]:
    state = await state_store.read_state(user_id)
    # Con demanda y reloj la cola omite los mixes asentados, como la del turno: si no, la precarga gastaría sus
    # peticiones de duración en pistas que el turno nunca resolverá.
    inputs = await prepare_turn(
        user_id,
        profile_store=profile_store,
        snapshot_store=snapshot_store,
        memory_store=memory_store,
        demand=state.demand,
        now=clock(),
    )
    # `inputs.demand` ya es la efectiva (`prepare_turn`): con `none` guardada y una radio sin construir es `filling`.
    if inputs.demand == DEMAND_NONE:
        return ()
    has_current = {key for key, duration in inputs.durations.items() if not isinstance(duration, Unqueried)}
    wanted = wanted_track_durations(inputs.queue, has_current)
    return tuple(
        DurationRequest(key, *inputs.names[key]) for key in wanted if key in inputs.names
    )
