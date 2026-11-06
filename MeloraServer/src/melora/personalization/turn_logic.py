"""Decisiones puras de un turno de generación (M23b S12d, spec m23b-generation §4 pasos 3 a 8).

Sin base, sin red y sin reloj. El ejecutor asíncrono llama a estas funciones y hace la E/S; aquí sólo se decide.
Lo que la spec fija: la duración (sin fila se salta, fila nula cuenta como decidido), DM-63 y el fin de ciclo.
Lo marcado «propio» son decisiones del orquestador o interpretaciones de esta pieza, revisables.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from melora.personalization.batch_plan import DAILY, DISCOVERY, MixRef, PlannedMix
from melora.personalization.mix_models import MixPresentation
from melora.personalization.candidate_memory import DurationState, MemoryHit, NoDuration, Seconds
from melora.personalization.candidate_resolver import CandidateOutcomeKind
from melora.personalization.generation_state_store import (
    DEMAND_FILLING,
    DEMAND_INITIAL,
    DEMAND_NONE,
    DEMAND_REGENERATION,
)
from melora.personalization.profile import TrackKey
from melora.personalization.tag_fill import TAG_FILL_UP_TO
from melora.personalization.radio_on_demand import is_on_demand, is_unbuilt_radio, radio_is_done
from melora.personalization.turn_queue import (
    MIX_MIN_ITEMS,
    MIX_TARGET_ITEMS,
    MixProgress,
    is_settled,
    min_items,
    target_items,
)

#: DM-42: intentos de resolución (llamadas a YouTube Music) por turno.
MIX_NEW_RESOLUTIONS_PER_TURN = 10
#: Spec §4: turnos de una regeneración tras los cuales un mix cuenta como hecho aunque no esté lleno.
REGEN_FILL_MAX_TURNS = 6
#: Spec §4: reintento cuando se agota el ciclo sin ningún mix publicable y sin nada publicado.
MIX_RETRY_AFTER = timedelta(hours=24)

OP_INITIAL = "initial"
OP_APPEND = "append"
OP_REGENERATION = "regeneration"

OUTCOME_PUBLISHED = "published"
OUTCOME_NO_CANDIDATES = "no_candidates"
OUTCOME_BUDGET_EXHAUSTED = "budget_exhausted"
OUTCOME_PROVIDER_DOWN = "provider_down"
OUTCOME_AWAITING_DURATION = "awaiting_duration"
OUTCOME_ATTEMPT_LIMIT = "attempt_limit"


@dataclass(frozen=True, slots=True)
class PublishAction:
    ref: MixRef
    op: str
    track_ids: tuple[uuid.UUID, ...]
    #: El del `PlannedMix`; el publicador lo exige en los mixes con semilla.
    presentation: MixPresentation | None = None


@dataclass(frozen=True, slots=True)
class ResolveTarget:
    ref: MixRef
    key: TrackKey
    duration_s: int


class TurnStop(StrEnum):
    BUDGET_EXHAUSTED = "budget_exhausted"
    PROVIDER_DOWN = "provider_down"
    ATTEMPT_LIMIT = "attempt_limit"
    QUEUE_EXHAUSTED = "queue_exhausted"


@dataclass(frozen=True, slots=True)
class TurnEnd:
    outcome: str
    counts_toward_cycle: bool
    demand_after: str
    needs_tag_fill: bool
    #: `None`: el siguiente turno llega en `MIX_TURN_INTERVAL` (o en `next_due_at` si la demanda es `none`).
    retry_after: timedelta | None
    #: Daily planificados con mix publicado o publicable, para `remove_surplus_daily`. Vacío si el ciclo sigue.
    keep_daily_slots: tuple[int, ...]


def assemble_mix_tracks(
    planned: Sequence[PlannedMix],
    memory: Mapping[TrackKey, MemoryHit],
    catalog_hits: Mapping[TrackKey, uuid.UUID],
    resolved_this_turn: Mapping[TrackKey, uuid.UUID],
) -> dict[MixRef, tuple[uuid.UUID, ...]]:
    """Qué pistas entran en cada mix, por mix y en el orden de sus candidatos.

    Un candidato entra si tiene `track_id` por memoria R0 `resolved`, por R2 (`catalog_hits`, acierto exacto
    en catálogo) o por haberse resuelto en este turno. Se deduplica por `track_id` dentro del mix y se corta
    en `MIX_TARGET_ITEMS`. Decisión del orquestador: no hay tabla intermedia; una regeneración acumula entre
    turnos sólo por la memoria y el replanificado determinista (A36 1, DM-37).
    """
    result: dict[MixRef, tuple[uuid.UUID, ...]] = {}
    for mix in planned:
        track_ids: list[uuid.UUID] = []
        for key in mix.candidates:
            if len(track_ids) >= target_items(mix.ref):
                break
            track_id = track_id_of(key, memory, catalog_hits, resolved_this_turn)
            if track_id is not None and track_id not in track_ids:
                track_ids.append(track_id)
        # DM-57: el relleno va después y sólo mientras el mix no llegue a `TAG_FILL_UP_TO` en total.
        for key in mix.fill_candidates:
            if len(track_ids) >= TAG_FILL_UP_TO:
                break
            track_id = track_id_of(key, memory, catalog_hits, resolved_this_turn)
            if track_id is not None and track_id not in track_ids:
                track_ids.append(track_id)
        result[mix.ref] = tuple(track_ids)
    return result


def track_id_of(
    key: TrackKey,
    memory: Mapping[TrackKey, MemoryHit],
    catalog_hits: Mapping[TrackKey, uuid.UUID],
    resolved_this_turn: Mapping[TrackKey, uuid.UUID],
) -> uuid.UUID | None:
    if key in resolved_this_turn:
        return resolved_this_turn[key]
    hit = memory.get(key)
    if hit is not None and hit.outcome == "resolved" and hit.track_id is not None:
        return hit.track_id
    return catalog_hits.get(key)


def publish_actions(
    planned: Sequence[PlannedMix],
    tracks_by_mix: Mapping[MixRef, tuple[uuid.UUID, ...]],
    progress: Mapping[MixRef, MixProgress],
    demand: str,
    now: datetime,
) -> tuple[PublishAction, ...]:
    """La operación del publicador que toca a cada mix; los que no escriben no aparecen.

    Decisión del orquestador:
    - sin fila (`published=False`) -> `initial`, que exige `MIX_MIN_ITEMS` o más. Eso incluye un Daily con
      `slot` nuevo en mitad de una regeneración;
    - con fila y demanda `initial` o `filling` -> `append` (propio: con al menos una pista que llevar);
    - con fila y demanda `regeneration` -> `regeneration` si el mix está vencido (`due_at <= now`, o sin plazo
      conocido), que exige `MIX_MIN_ITEMS` o más; si no las tiene se conserva lo anterior. Un mix que ya no está
      vencido es uno que este ciclo ya regeneró (la regeneración le pone un plazo nuevo): se llena por el final
      (`append`, H2) en vez de publicar otra generación en cada turno;
    - demanda `none` no escribe nada (propio).

    La radio `on_demand` ya tiene fila (`published`): lo suyo es `append`, o `regeneration` si la volvieron a pedir
    estando vieja, y se publica a `min_items` (5) en vez de 12.
    """
    if demand == DEMAND_NONE:
        return ()
    actions: list[PublishAction] = []
    for mix in planned:
        track_ids = tracks_by_mix.get(mix.ref, ())
        state = progress.get(mix.ref)
        minimum = min_items(mix.ref)
        if state is None or not state.published:
            if len(track_ids) >= minimum:
                actions.append(PublishAction(mix.ref, OP_INITIAL, track_ids, mix.presentation))
        elif (demand == DEMAND_REGENERATION or state.regeneration_requested) and (
            state.due_at is None or state.due_at <= now
        ):
            if len(track_ids) >= minimum:
                actions.append(PublishAction(mix.ref, OP_REGENERATION, track_ids, mix.presentation))
        elif demand in (DEMAND_INITIAL, DEMAND_FILLING, DEMAND_REGENERATION) and track_ids:
            # La radio `on_demand` ya tiene fila vacía: su primera pista visible llega con `minimum` pistas (m23c §4.5).
            if is_on_demand(mix.ref) and state.filled == 0 and len(track_ids) < minimum:
                continue
            actions.append(PublishAction(mix.ref, OP_APPEND, track_ids))
    return tuple(actions)


def radios_to_close(
    planned: Sequence[PlannedMix],
    tracks_by_mix: Mapping[MixRef, tuple[uuid.UUID, ...]],
    progress: Mapping[MixRef, MixProgress],
    unread_graph_refs: Collection[MixRef] = frozenset(),
) -> tuple[MixRef, ...]:
    """Radios `on_demand` sin ninguna pista publicada y sin material para publicar (m23c §4.5, «sin grafo»).

    Se llama cuando el turno deja el usuario sin demanda: tras sus turnos la fila queda con 0 ítems e `is_filling = false`.
    Una radio con el grafo de su semilla aún sin leer no se cierra: no se sabe todavía que no hay material (R-sG2).
    """
    return tuple(
        mix.ref
        for mix in planned
        if is_unbuilt_radio(mix.ref, progress)
        and mix.ref not in unread_graph_refs
        and len(tracks_by_mix.get(mix.ref, ())) < min_items(mix.ref)
    )


def done_radios_to_close(
    planned: Sequence[PlannedMix],
    tracks_by_mix: Mapping[MixRef, tuple[uuid.UUID, ...]],
    progress: Mapping[MixRef, MixProgress],
) -> tuple[MixRef, ...]:
    """Radios `on_demand` que se siguen llenando, con alguna pista, cuando el turno deja al usuario sin demanda (R-sG1/R-sG2).

    Sin demanda toda radio planificada está hecha: lo que no llegó al objetivo se queda como está (una radio corta
    terminada), y sin cerrarla `is_filling` la mantendría reclamable para siempre. La radio sin ninguna pista la cierra
    `radios_to_close`.
    """
    return tuple(
        mix.ref
        for mix in planned
        if is_on_demand(mix.ref)
        and (state := progress.get(mix.ref)) is not None
        and not state.full
        and (state.filled > 0 or len(tracks_by_mix.get(mix.ref, ())) >= min_items(mix.ref))
    )


def next_to_resolve(
    queue: Sequence[tuple[MixRef, TrackKey]],
    durations: Mapping[TrackKey, DurationState],
    decided: Collection[TrackKey],
    attempted_this_turn: Collection[TrackKey],
) -> ResolveTarget | None:
    """El siguiente candidato de la cola con duración, o `None` si no queda ninguno.

    `Unqueried` (o clave ausente del mapa) se salta sin reservar: sigue pendiente. `NoDuration` cuenta como
    decidido en este turno y se salta (su persistencia es la fila nula de duración, no la memoria). Se saltan
    también los ya decididos y los ya intentados en este turno (propio: evita repetir un `TRANSIENT`).
    """
    for ref, key in queue:
        if key in decided or key in attempted_this_turn:
            continue
        state = durations.get(key)
        if isinstance(state, Seconds):
            return ResolveTarget(ref, key, state.value)
        if isinstance(state, NoDuration):
            continue
    return None


def should_stop(
    last_outcome: CandidateOutcomeKind | None,
    attempts_this_turn: int,
    *,
    queue_exhausted: bool = False,
) -> TurnStop | None:
    """Si el turno acaba tras el último intento. `TRANSIENT` no para: sigue y cuenta para el tope de 10."""
    if last_outcome is CandidateOutcomeKind.NO_BUDGET:
        return TurnStop.BUDGET_EXHAUSTED
    if last_outcome is CandidateOutcomeKind.RATE_LIMITED:
        return TurnStop.PROVIDER_DOWN
    if attempts_this_turn >= MIX_NEW_RESOLUTIONS_PER_TURN:
        return TurnStop.ATTEMPT_LIMIT
    if queue_exhausted:
        return TurnStop.QUEUE_EXHAUSTED
    return None


def decide_turn_end(
    planned: Sequence[PlannedMix],
    tracks_by_mix: Mapping[MixRef, tuple[uuid.UUID, ...]],
    progress: Mapping[MixRef, MixProgress],
    durations: Mapping[TrackKey, DurationState],
    decided: Collection[TrackKey],
    demand: str,
    now: datetime,
    *,
    resolved_this_turn: int,
    stop: TurnStop | None,
    cycle_turns_before: int,
    tag_fill_requested: bool,
    published: bool,
    unread_graph_refs: Collection[MixRef] = frozenset(),
) -> TurnEnd:
    """Resultado del turno, si cuenta para el ciclo y qué demanda queda.

    `unread_graph_refs` son las radios `on_demand` cuya semilla aún no tiene leído su grafo en Last.fm (S11b). Un turno
    sin resolver nada con alguna de ellas pendiente espera, como DM-63: no cuenta para el ciclo, así que el cierre «sin
    grafo» sólo corre desde que el grafo es conocido, vacío o no.

    `decided` es todo lo decidido (R0, R2, resuelto o rechazado en el turno, duración nula). `cycle_turns_before`
    son los turnos del ciclo sin éste; el turno suma uno salvo DM-63 (propio: se compara `>= 6` ya con él).
    `tag_fill_requested` es el `needs_tag_fill` que dejó un turno anterior. `published` es lo que el publicador
    confirmó (R2-H3): una acción planificada cuyo `append` no añadió nada nuevo no cuenta.

    Un mix está hecho con 25 pistas, totalmente decidido (los `Unqueried` cuentan como no decididos) o, en una
    regeneración, con `cycle_turns >= REGEN_FILL_MAX_TURNS`.

    Prioridad del resultado (propia): `published` > `budget_exhausted` / `provider_down` / `attempt_limit` (según `stop`) >
    `awaiting_duration` > `no_candidates`. Con DM-63 exacto, `counts_toward_cycle` es falso si y sólo si en el
    turno no se resolvió nada y todo lo que queda sin decidir es `Unqueried`, aunque otra vía haya publicado.
    """
    awaiting = _is_awaiting_duration(
        planned, tracks_by_mix, durations, decided, resolved_this_turn, progress, demand, now
    ) or (resolved_this_turn == 0 and any(mix.ref in unread_graph_refs for mix in planned))
    cycle_after = cycle_turns_before + (0 if awaiting else 1)
    regenerating_expired = demand == DEMAND_REGENERATION and cycle_after >= REGEN_FILL_MAX_TURNS

    def count(mix: PlannedMix) -> int:
        return len(tracks_by_mix.get(mix.ref, ()))

    def is_published(mix: PlannedMix) -> bool:
        state = progress.get(mix.ref)
        return state is not None and state.published

    def fully_decided(mix: PlannedMix) -> bool:
        return all(key in decided for key in mix.candidates)

    def fill_decided(mix: PlannedMix) -> bool:
        # Con relleno por decidir el mix aún no está hecho, pero `wants_tag_fill` sigue mirando sólo lo normal.
        return fully_decided(mix) and all(key in decided for key in mix.fill_candidates)

    def needs_fill(mix: PlannedMix) -> bool:
        # DM-57: Deep Cuts corto no pide relleno ni bloquea; sólo Daily y Discovery.
        return mix.ref[0] in (DAILY, DISCOVERY) and fully_decided(mix) and count(mix) < MIX_MIN_ITEMS

    def is_settled_published(mix: PlannedMix) -> bool:
        # El plan de este turno puede ser más corto que lo publicado (rotación, candidatos que salen).
        state = progress.get(mix.ref)
        return state is not None and is_settled(state, demand, now)

    def is_done(mix: PlannedMix) -> bool:
        if is_on_demand(mix.ref):
            return is_settled_published(mix) or radio_is_done(
                count=count(mix), min_items=min_items(mix.ref), target=target_items(mix.ref),
                fully_decided=fully_decided(mix), cycle_turns_after=cycle_after,
                graph_known=mix.ref not in unread_graph_refs,
            )
        if count(mix) >= MIX_TARGET_ITEMS or regenerating_expired or is_settled_published(mix):
            return True
        if needs_fill(mix):
            # Con `fill_candidates` vacío `fill_decided` es cierto de salida (R1-1). Y el relleno es asíncrono:
            # las etiquetas llegan por el bucle de señales en turnos posteriores, así que sin candidatos de
            # relleno se espera al tope de turnos en vez de darlo por intentado. Se agota por mix (R1-2).
            fill_tried = bool(mix.fill_candidates) and fill_decided(mix)
            return tag_fill_requested and (fill_tried or cycle_after >= REGEN_FILL_MAX_TURNS)
        filled_up = bool(mix.fill_candidates) and count(mix) >= TAG_FILL_UP_TO
        return fill_decided(mix) or filled_up

    def is_publishable(mix: PlannedMix) -> bool:
        return is_published(mix) or count(mix) >= min_items(mix.ref)

    outcome = _outcome(published, stop, awaiting)
    all_done = all(is_done(mix) for mix in planned)
    any_publishable = any(is_publishable(mix) for mix in planned)
    any_published = any(is_published(mix) for mix in planned)
    keep_daily = tuple(
        mix.ref[1] for mix in planned if mix.ref[0] == DAILY and is_publishable(mix)
    )

    if all_done and any_publishable:
        return TurnEnd(outcome, not awaiting, DEMAND_NONE, False, None, keep_daily)

    filling = [mix for mix in planned if needs_fill(mix)]
    if any(not is_done(mix) for mix in filling):
        return TurnEnd(outcome, not awaiting, demand, True, None, ())

    if all_done:
        if not filling:
            # Nada publicable y nada que rellenar (p. ej. sólo Deep Cuts corto o tanda vacía): no hay más que hacer.
            return TurnEnd(outcome, not awaiting, DEMAND_NONE, False, None, keep_daily)
        # Nada publicable y el relleno intentado: se reintenta al agotar los turnos, no antes.
        if tag_fill_requested and cycle_after >= REGEN_FILL_MAX_TURNS:
            if any_published:
                return TurnEnd(outcome, not awaiting, DEMAND_NONE, False, None, keep_daily)
            return TurnEnd(outcome, not awaiting, demand, False, MIX_RETRY_AFTER, ())
        return TurnEnd(outcome, not awaiting, demand, True, None, ())
    # El relleno ya intentado se conserva puesto: si no, el turno siguiente lo pediría de nuevo.
    return TurnEnd(outcome, not awaiting, demand, bool(filling) and tag_fill_requested, None, ())


def _is_awaiting_duration(
    planned: Sequence[PlannedMix],
    tracks_by_mix: Mapping[MixRef, tuple[uuid.UUID, ...]],
    durations: Mapping[TrackKey, DurationState],
    decided: Collection[TrackKey],
    resolved_this_turn: int,
    progress: Mapping[MixRef, MixProgress],
    demand: str,
    now: datetime,
) -> bool:
    """DM-63: nada resuelto y todo lo pendiente (de los mixes sin 25 y no asentados) es `Unqueried`.

    Los mixes asentados no entran en la cola (`candidate_queue`), así que tampoco cuentan aquí: cola y DM-63
    tienen que medir lo mismo.
    """
    if resolved_this_turn > 0:
        return False
    pending = [
        key
        for mix in planned
        if len(tracks_by_mix.get(mix.ref, ())) < target_items(mix.ref)
        and not (mix.ref in progress and is_settled(progress[mix.ref], demand, now))
        for key in (*mix.candidates, *mix.fill_candidates)
        if key not in decided
    ]
    if not pending:
        return False
    return all(_is_unqueried(durations.get(key)) for key in pending)


def _is_unqueried(state: DurationState | None) -> bool:
    return state is None or not isinstance(state, (Seconds, NoDuration))


def _outcome(published: bool, stop: TurnStop | None, awaiting: bool) -> str:
    if published:
        return OUTCOME_PUBLISHED
    if stop is TurnStop.BUDGET_EXHAUSTED:
        return OUTCOME_BUDGET_EXHAUSTED
    if stop is TurnStop.PROVIDER_DOWN:
        return OUTCOME_PROVIDER_DOWN
    if stop is TurnStop.ATTEMPT_LIMIT:
        return OUTCOME_ATTEMPT_LIMIT
    if awaiting:
        return OUTCOME_AWAITING_DURATION
    return OUTCOME_NO_CANDIDATES
