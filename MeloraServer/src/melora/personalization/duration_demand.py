"""Qué duraciones hay que pedir a Last.fm para un usuario (M23b S3c-1, ADR-0036 punto 14, DM-59 a DM-62).

Las pide el bucle de señales, nunca el generador. Sólo se calcula para usuarios con demanda distinta de `none`.
Reutiliza `prepare_turn`, o sea la misma cola que verá el turno, y descarta las pistas que ya tienen duración vigente
(`NoDuration` ya está en `decided`, así que no llega a la cola). Un candidato sin nombre tampoco llega a la cola.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from melora.personalization.candidate_memory import Unqueried
from melora.personalization.generation_state_store import DEMAND_NONE
from melora.personalization.generation_turn import prepare_turn
from melora.personalization.profile import TrackKey
from melora.personalization.turn_queue import wanted_track_durations


@dataclass(frozen=True, slots=True)
class DurationRequest:
    key: TrackKey
    artist_name: str
    title: str


async def wanted_durations_for(
    user_id: uuid.UUID, *, state_store, profile_store, snapshot_store, memory_store
) -> tuple[DurationRequest, ...]:
    state = await state_store.read_state(user_id)
    if state.demand == DEMAND_NONE:
        return ()
    inputs = await prepare_turn(
        user_id, profile_store=profile_store, snapshot_store=snapshot_store, memory_store=memory_store
    )
    has_current = {key for key, duration in inputs.durations.items() if not isinstance(duration, Unqueried)}
    wanted = wanted_track_durations(inputs.queue, has_current)
    return tuple(
        DurationRequest(key, *inputs.names[key]) for key in wanted if key in inputs.names
    )
