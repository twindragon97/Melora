"""Cola de candidatos de un turno y duraciones deseadas (M23b S7f, spec m23b-generation §4 paso 3, ADR-0014 §3.3.3).

Pura: sin base, sin red y sin reloj. La spec fija «primero los mixes nunca publicados, después los más
vencidos» y la deduplicación por `track_key` entre todos los mixes de la tanda antes de resolver. El
reparto **en dos pasadas es decisión propia** (la spec no concreta el reparto dentro de la tanda),
derivado de la publicación por etapas (DM-43): un mix nunca publicado se publica a 12 pistas y crece
hasta 25.

1. Los mixes nunca publicados, en su orden de prioridad, aportan hasta llegar a `MIX_MIN_ITEMS`.
2. Todos los mixes (nunca publicados primero, después por vencimiento, el más antiguo antes) aportan
   hasta `MIX_TARGET_ITEMS`.

Dentro de un mix los candidatos van en el orden de su lista. Un mix cuenta `filled` (resueltas o
asignadas) más lo ya puesto en la cola. Una pista repetida entre mixes sale una sola vez, en el primero
que la alcanza, y consume una sola unidad. Los candidatos ya decididos (R0, R2, duración nula) no salen.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from melora.personalization.batch_plan import MixRef, PlannedMix
from melora.personalization.candidate_memory import DurationState, NoDuration, Seconds
from melora.personalization.profile import TrackKey
from melora.personalization.radio_on_demand import RADIO_ON_DEMAND_MIN_PUBLISH, RADIO_ON_DEMAND_TARGET, is_on_demand

MIX_MIN_ITEMS = 12
MIX_TARGET_ITEMS = 25
DURATION_PREFETCH = 20


def min_items(ref: MixRef) -> int:
    """Pistas con las que se publica un mix: 12, o 5 en la radio `on_demand` (m23c §4.5)."""
    return RADIO_ON_DEMAND_MIN_PUBLISH if is_on_demand(ref) else MIX_MIN_ITEMS


def target_items(ref: MixRef) -> int:
    """Pistas a las que llega un mix llenándose: 25, o 50 en la radio `on_demand`."""
    return RADIO_ON_DEMAND_TARGET if is_on_demand(ref) else MIX_TARGET_ITEMS


@dataclass(frozen=True, slots=True)
class MixProgress:
    published: bool
    #: Pistas ya resueltas o asignadas a ese mix.
    filled: int
    due_at: datetime | None = None
    #: El mix está publicado y ya no se llena (`is_filling` falso). `filled` no sirve para saberlo: sólo cuenta
    #: los mixes que se están llenando.
    full: bool = False
    #: Radio `on_demand` vencida y pedida de nuevo (`radio_regeneration_requested`): se regenera con cualquier demanda
    #: salvo `none`, no sólo con `regeneration`, porque el usuario puede estar aún en `initial` o `filling`.
    regeneration_requested: bool = False


_NEVER_PUBLISHED = MixProgress(published=False, filled=0)


def is_settled(state: MixProgress, demand: str | None, now: datetime | None) -> bool:
    """Publicado y lleno, y no es el mix vencido de una regeneración (que sí hay que reconstruir).

    Sin `demand` o sin `now` nada se da por asentado. El criterio de «vencido» es el de `publish_actions`.
    """
    if not state.full or demand is None or now is None:
        return False
    if state.regeneration_requested:
        return demand == "none"
    due = state.due_at is None or state.due_at <= now
    # Literal y no la constante de `generation_state_store`: importarla metería SQLAlchemy en este módulo puro.
    return not (demand == "regeneration" and due)


def candidate_queue(
    planned: Sequence[PlannedMix],
    progress: Mapping[MixRef, MixProgress],
    decided: Collection[TrackKey],
    durations: Mapping[TrackKey, DurationState] | None = None,
    *,
    demand: str | None = None,
    now: datetime | None = None,
) -> tuple[tuple[MixRef, TrackKey], ...]:
    """`durations` es lo conocido de cada candidato; `None` equivale a que todos tienen duración.

    Con `demand` y `now`, un mix publicado y lleno fuera de regeneración vencida no aporta candidatos: no se
    gastan resoluciones en lo que el turno ya no publicará.

    Un `Unqueried` (o ausente) sale en la cola, para que se le pida la duración, pero no consume hueco:
    no se puede resolver todavía, así que no debe impedir que entre el siguiente con duración (spec §4,
    «Turno vacío por duración»; así la cola y DM-63 miden lo mismo).
    """

    def state(mix: PlannedMix) -> MixProgress:
        return progress.get(mix.ref, _NEVER_PUBLISHED)

    # La radio `on_demand` va delante de todo (m23c §4.5): la pidió el usuario y espera mirando «Building».
    radios = [
        mix for mix in planned
        if is_on_demand(mix.ref) and not (mix.ref in progress and is_settled(state(mix), demand, now))
    ]
    periodic = [mix for mix in planned if not is_on_demand(mix.ref)]
    never_published = [mix for mix in periodic if not state(mix).published]
    # `sorted` es estable: a igual vencimiento manda el orden de prioridad. Sin fecha, el más vencido.
    published = sorted(
        (mix for mix in periodic if state(mix).published and not is_settled(state(mix), demand, now)),
        key=lambda mix: (state(mix).due_at is not None, state(mix).due_at or datetime.min),
    )

    queue: list[tuple[MixRef, TrackKey]] = []
    taken: set[TrackKey] = set(decided)
    queued_per_mix: dict[MixRef, int] = {}

    def fill(mixes: Sequence[PlannedMix], goal: int) -> None:
        for mix in mixes:
            count = state(mix).filled + queued_per_mix.get(mix.ref, 0)
            for key in (*mix.candidates, *mix.fill_candidates):
                # El relleno nunca pasa de `MIX_MIN_ITEMS` (DM-57), aunque la pasada pida 25.
                limit = min(goal, MIX_MIN_ITEMS) if key in mix.fill_candidates else min(goal, target_items(mix.ref))
                if count >= limit:
                    break
                if key in taken:
                    continue
                taken.add(key)
                queue.append((mix.ref, key))
                if durations is None or isinstance(durations.get(key), (Seconds, NoDuration)):
                    count += 1
            queued_per_mix[mix.ref] = count - state(mix).filled

    fill(radios, RADIO_ON_DEMAND_TARGET)
    fill(never_published, MIX_MIN_ITEMS)
    fill(never_published + published, MIX_TARGET_ITEMS)
    return tuple(queue)


def wanted_track_durations(
    queue: Sequence[tuple[MixRef, TrackKey]],
    has_current_duration: Collection[TrackKey],
    *,
    limit: int = DURATION_PREFETCH,
) -> tuple[TrackKey, ...]:
    """Las primeras `limit` pistas de la cola sin fila de duración vigente, en el orden de la cola.

    La cola ya excluye los decididos, así que aquí sólo queda descartar las que ya tienen duración.
    """
    wanted = [key for _, key in queue if key not in has_current_duration]
    return tuple(wanted[:limit])
