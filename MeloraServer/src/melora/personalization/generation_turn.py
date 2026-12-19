"""Ejecutor asíncrono de un turno de generación.

Orquesta piezas ya hechas: reclama a un usuario, carga perfil y fotografía, planifica, consulta memoria por lotes,
resuelve hasta `MIX_NEW_RESOLUTIONS_PER_TURN` candidatos, publica y anota el resultado. Las decisiones están en
`turn_logic`; aquí sólo se hace la E/S. El relleno por etiquetas (`tag_fill_plan`) entra sólo con la bandera
`needs_tag_fill` puesta y un `tag_store`.

Nombres. `MatchTarget` busca por el nombre real, no por la clave normalizada. Los candidatos vienen de dos sitios:
las pistas de `top_tracks` (título `TopTrack.title`, artista `artist_names`, o sea `graph_artist`) y las
conocidas del perfil (`signal_names`, de `personalization_signal`: `top_track`, `loved` y `recent_track`). Los likes
son pistas del catálogo y casi siempre llegan ya con `track_id` por R2, así que no necesitan nombre. Un candidato
sin nombre no se resuelve: cuenta como decidido en el turno.

Guarda cambiada (decisión propia): el publicador devuelve `link_lost=True` cuando el vínculo de
Last.fm ya no casa (un mix borrado no lo activa). Ante eso el turno deja de publicar, no llama a
`remove_surplus_daily` y
registra `no_candidates` sin contar para el ciclo y con la demanda intacta, nunca `published`.

Fallo a mitad de turno (decisión propia): `record_turn` va en un `finally`; si el turno lanzó, anota
`provider_down` sin contar para el ciclo, conserva la demanda y aplaza `MIX_TURN_INTERVAL`, y la excepción se
relanza para que el bucle del worker la registre. Sin nombres de usuario de Last.fm ni de pistas en los logs.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

from melora.personalization.because import BECAUSE_WINDOW_DAYS, candidate_artist_keys, choose_seed, select_albums
from melora.personalization.batch_plan import DAILY, MixRef, PlannedMix, plan_batch, seeded_candidates, seed_of, unverifiable_seeded
from melora.personalization.candidate_memory import (
    DurationState,
    MemoryHit,
    NoDuration,
    preferred_providers,
    settle_unfetchable,
)
from melora.personalization.candidate_resolver import CandidateOutcome, CandidateOutcomeKind, MixCandidate
from melora.personalization.generation_snapshot_store import GenerationSnapshot
from melora.personalization.generation_state_store import (
    DEMAND_NONE,
    DEMAND_REGENERATION,
    MIX_TURN_INTERVAL,
    GenerationState,
    TurnGuard,
)
from melora.personalization.graph_provider_access import SIMILAR_ARTISTS, TRACK_DURATION
from melora.personalization.profile import Profile, Seed, TrackKey
from melora.personalization.quick_picks import select_quick_picks
from melora.personalization.tag_fill_plan import add_tag_fill
from melora.personalization.turn_logic import (
    OP_APPEND,
    OP_INITIAL,
    MIX_RETRY_AFTER,
    OP_REGENERATION,
    OUTCOME_NO_CANDIDATES,
    OUTCOME_PROVIDER_DOWN,
    PublishAction,
    TurnEnd,
    TurnStop,
    assemble_mix_tracks,
    decide_turn_end,
    next_to_resolve,
    publish_actions,
    done_radios_to_close,
    radios_to_close,
    should_stop,
    track_id_of,
)
from melora.personalization.radio_on_demand import RADIO_ON_DEMAND_IDLE_TTL, effective_demand, is_on_demand
from melora.personalization.turn_queue import candidate_queue
from melora.personalization.ytm_budget_store import YTM_BACKGROUND_MIN_INTERVAL_SECONDS

logger = logging.getLogger(__name__)

#: Esperas por candidato al espaciado antes de dar el presupuesto por agotado (otro worker puede ganar la reserva).
MAX_SPACING_WAITS = 5
#: Tope de tiempo de un turno. El peor caso sin tope son 10 intentos x 25 s de espera, y `claim_next` solo aparta
#: al usuario `MIX_TURN_INTERVAL` (5 min): pasado ese arriendo otro worker podria reclamarlo a mitad de turno.
TURN_TIME_BUDGET = timedelta(minutes=4)


class Resolver(Protocol):
    def __call__(self, candidate: MixCandidate, *, jitter_fraction: float) -> Awaitable[CandidateOutcome]: ...


def similar_graph_readable(snapshot: GenerationSnapshot) -> bool:
    """Hay grafo de similares si algún proveedor aportó al menos una fila al snapshot."""
    return bool(snapshot.contributing.get(SIMILAR_ARTISTS))


def names_by_key(snapshot: GenerationSnapshot) -> dict[TrackKey, tuple[str, str]]:
    """`TrackKey -> (artista, título)` de lo que se puede buscar.

    Primero los nombres de las señales del usuario (las conocidas) y encima los de la caché de Last.fm, que mandan
    cuando existen. Sin nombre de artista no hay entrada.
    """
    names: dict[TrackKey, tuple[str, str]] = {**snapshot.tag_track_names, **snapshot.signal_names}
    for artist_key, tracks in snapshot.top_tracks.items():
        artist_name = snapshot.artist_names.get(artist_key)
        if not artist_name:
            continue
        for track in tracks:
            names[(artist_key, track.title_key)] = (artist_name, track.title)
    return names


@dataclass(frozen=True, slots=True)
class TurnInputs:
    """Todo lo que se sabe de un usuario antes de resolver: lo comparten el turno y la demanda de duraciones.

    `decided` es mutable a propósito: el turno lo amplía con lo que decide, y quien sólo lee lo ignora.
    """

    snapshot: GenerationSnapshot
    planned: tuple[PlannedMix, ...]
    keys: list[TrackKey]
    memory: Mapping[TrackKey, MemoryHit]
    catalog: Mapping[TrackKey, uuid.UUID]
    durations: Mapping[TrackKey, DurationState]
    names: Mapping[TrackKey, tuple[str, str]]
    unnamed: set[TrackKey]
    decided: set[TrackKey]
    queue: tuple[tuple[MixRef, TrackKey], ...]
    seeds: tuple[Seed, ...] = ()
    #: La demanda con la que se juega el turno: la guardada, o `filling` si una radio `on_demand` espera con `none`.
    demand: str = DEMAND_NONE
    #: `(kind, seed_key)` que la selección aún considera (`seeded_candidates`).
    seeded_candidates: frozenset[tuple[str, str]] = frozenset()


async def load_snapshot(user_id: uuid.UUID, *, profile_store, snapshot_store) -> tuple[Profile, GenerationSnapshot]:
    """Perfil y fotografía de un usuario: la parte de `prepare_turn` que también necesita la demanda del pool."""
    use_history = await profile_store.read_use_listening_history(user_id)
    profile = await profile_store.load_profile(user_id)
    return profile, await snapshot_store.load(user_id, profile, use_listening_history=use_history)


#: Rondas como mucho al planificar descontando las claves muertas.
MAX_PLAN_ROUNDS = 3


def plan_for(
    profile: Profile, snapshot: GenerationSnapshot, *, excluded: Collection[TrackKey] = frozenset()
) -> tuple[PlannedMix, ...]:
    """El plan de la tanda con `excluded` ya descontado (ver `settle_plan`)."""
    return plan_batch(
        profile,
        snapshot.similar,
        snapshot.top_tracks,
        snapshot.discovery_excluded,
        recent_tracks=snapshot.recent_tracks,
        recent_artists=snapshot.recent_artists,
        published_tracks=snapshot.published_tracks,
        excluded=excluded,
        artist_tags=snapshot.artist_tags,
        tag_tracks=snapshot.tag_tracks,
        radio_recent_plays=snapshot.radio_recent_plays,
        held_radio_seed=snapshot.held_radio_seed,
        previous_radio_seed=snapshot.previous_radio_seed,
        on_demand_radios=snapshot.on_demand_radios,
    )


@dataclass(frozen=True, slots=True)
class SettledPlan:
    """El plan de la última ronda y las lecturas sobre sus claves (todas de esa misma ronda)."""

    planned: tuple[PlannedMix, ...]
    keys: list[TrackKey]
    memory: Mapping[TrackKey, MemoryHit]
    catalog: Mapping[TrackKey, uuid.UUID]
    durations: Mapping[TrackKey, DurationState]


async def settle_plan(profile: Profile, snapshot: GenerationSnapshot, memory_store) -> SettledPlan:
    """Planifica por punto fijo descontando las claves muertas.

    La rotación pone delante las pistas frescas, que en una regeneración son sobre todo las que fallaron en
    el ciclo anterior; si las muertas ocupan huecos y topes por artista, la tanda publica mixes cortos. Muerta es una
    clave sin `track_id` (ni `resolved` ni en catálogo) que además está `rejected` o `no_match` en memoria, tiene
    `NoDuration` o no tiene nombre buscable. Lo `resolved` y lo que está en catálogo nunca está muerto. Como mucho
    `MAX_PLAN_ROUNDS` rondas, o hasta que no aparezcan muertas nuevas; sólo lecturas.
    """
    names = names_by_key(snapshot)
    excluded: set[TrackKey] = set()
    for _ in range(MAX_PLAN_ROUNDS):
        planned = plan_for(profile, snapshot, excluded=excluded)
        keys = list(dict.fromkeys(key for mix in planned for key in mix.candidates))
        memory = await memory_store.decided(keys)
        catalog = await memory_store.exact_catalog_matches(keys)
        durations: Mapping[TrackKey, DurationState] = settle_unfetchable(
            await memory_store.durations(
                keys,
                readable=snapshot.readable[TRACK_DURATION],
                preferred=preferred_providers(snapshot.top_tracks, snapshot.tag_tracks),
            ),
            fetchable=snapshot.fetchable[TRACK_DURATION],
        )
        dead = {
            key
            for key in keys
            if _is_dead(key, memory.get(key), key in catalog, durations.get(key), key in names)
        }
        if dead <= excluded:
            break
        excluded |= dead
    return SettledPlan(planned, keys, memory, catalog, durations)


def _is_dead(
    key: TrackKey, hit: MemoryHit | None, in_catalog: bool, duration: DurationState | None, has_name: bool
) -> bool:
    # Lo que ya tiene `track_id` se publica sin mirar la duración (`assemble_mix_tracks`): no está muerto.
    if in_catalog or (hit is not None and hit.outcome == "resolved"):
        return False
    if isinstance(duration, NoDuration):
        return True
    return hit is not None or not has_name


async def prepare_turn(
    user_id: uuid.UUID,
    *,
    profile_store,
    snapshot_store,
    memory_store,
    tag_store=None,
    tag_fill: bool = False,
    demand: str | None = None,
    now: datetime | None = None,
) -> TurnInputs:
    """Perfil, fotografía, plan, R0/R2, duraciones, decididos y cola de un usuario (sólo lectura).

    `demand` y `now` (los del turno) hacen que la cola omita los mixes publicados y llenos; sin ellos no omite.

    Con `tag_fill` y un `tag_store` se añade el relleno por etiquetas; sin ellos no se lee nada de etiquetas.
    """
    profile, snapshot = await load_snapshot(user_id, profile_store=profile_store, snapshot_store=snapshot_store)
    settled = await settle_plan(profile, snapshot, memory_store)
    planned, keys, memory, catalog, durations = (
        settled.planned, settled.keys, settled.memory, settled.catalog, settled.durations
    )

    names = names_by_key(snapshot)
    if tag_fill and tag_store is not None:
        decided_normal = {*memory, *catalog, *(key for key in keys if key not in names)}
        decided_normal.update(key for key, state in durations.items() if isinstance(state, NoDuration))
        fill = await add_tag_fill(
            planned,
            profile=profile,
            snapshot=snapshot,
            tag_store=tag_store,
            memory_store=memory_store,
            memory=memory,
            catalog=catalog,
            durations=durations,
            decided=decided_normal,
        )
        planned, memory, catalog, durations = fill.planned, fill.memory, fill.catalog, fill.durations
        names = {**fill.names, **names}
        keys = list(dict.fromkeys(key for mix in planned for key in (*mix.candidates, *mix.fill_candidates)))
    unnamed = {key for key in keys if key not in names}
    decided: set[TrackKey] = {*memory, *catalog, *unnamed}
    decided.update(key for key, duration in durations.items() if isinstance(duration, NoDuration))
    turn_demand = demand if demand is None else effective_demand(demand, snapshot.progress)
    queue = candidate_queue(planned, snapshot.progress, decided, durations, demand=turn_demand, now=now)
    return TurnInputs(
        snapshot, planned, keys, memory, catalog, durations, names, unnamed, decided, queue, profile.seeds,
        turn_demand or DEMAND_NONE,
        seeded_candidates(
            profile, snapshot.similar, snapshot.artist_tags, snapshot.radio_recent_plays,
            held_radio_seed=snapshot.held_radio_seed, previous_radio_seed=snapshot.previous_radio_seed,
        ),
    )


class GenerationTurnRunner:
    def __init__(
        self,
        *,
        state_store,
        profile_store,
        snapshot_store,
        memory_store,
        publisher,
        resolve: Resolver,
        jitter: Callable[[], float],
        tag_store=None,
        recommendation_store=None,
        graph_demand_store=None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._sleep = sleep
        self._graph_demand_store = graph_demand_store
        self._tag_store = tag_store
        self._recommendation_store = recommendation_store
        self._state_store = state_store
        self._profile_store = profile_store
        self._snapshot_store = snapshot_store
        self._memory_store = memory_store
        self._publisher = publisher
        self._resolve = resolve
        self._jitter = jitter
        self._clock = clock

    async def run_once(self) -> bool:
        """Un turno del siguiente usuario con demanda. `False` si no había nadie."""
        claimed = await self._state_store.claim_next()
        if claimed is None:
            return False
        state = await self._state_store.read_state(claimed.user_id)
        guard = claimed.guard
        end: TurnEnd | None = None
        try:
            end = await self._play_turn(guard, state)
        finally:
            await self._record(guard, state, end)
        return True

    async def _record(self, guard: TurnGuard, state: GenerationState, end: TurnEnd | None) -> None:
        if end is None:
            logger.error("generation turn failed user=%s", guard.user_id)
            await self._state_store.record_turn(
                guard,
                OUTCOME_PROVIDER_DOWN,
                counts_toward_cycle=False,
                next_not_before=self._clock() + MIX_TURN_INTERVAL,
                demand_after=state.demand,
                needs_tag_fill=state.needs_tag_fill,
            )
            return
        # Con demanda `none` el plazo no se usa: `promote_due_regenerations` pone `not_before = now()` al reactivar.
        next_not_before = self._clock() + (end.retry_after or MIX_TURN_INTERVAL)
        await self._state_store.record_turn(
            guard,
            end.outcome,
            counts_toward_cycle=end.counts_toward_cycle,
            next_not_before=next_not_before,
            demand_after=end.demand_after,
            needs_tag_fill=end.needs_tag_fill,
            reset_cycle=end.retry_after is not None,
        )

    async def _play_turn(self, guard: TurnGuard, state: GenerationState) -> TurnEnd:
        user_id = guard.user_id
        inputs = await prepare_turn(
            user_id,
            profile_store=self._profile_store,
            snapshot_store=self._snapshot_store,
            memory_store=self._memory_store,
            tag_store=self._tag_store,
            tag_fill=state.needs_tag_fill,
            demand=state.demand,
            now=self._clock(),
        )
        snapshot, planned, keys = inputs.snapshot, inputs.planned, inputs.keys
        memory, catalog, durations = inputs.memory, inputs.catalog, inputs.durations
        decided, unnamed = inputs.decided, inputs.unnamed
        demand = inputs.demand

        # La radio `on_demand` publica antes de resolver nada, con lo ya materializado («arranque inmediato»).
        early_refs, early_link_held, early_published = await self._publish_materialized_radios(guard, inputs)
        if not early_link_held:
            logger.warning("generation turn aborted: link changed user=%s", user_id)
            return TurnEnd(OUTCOME_NO_CANDIDATES, False, demand, state.needs_tag_fill, None, ())
        # Después de esa publicación: la demanda toma bloqueos de filas compartidas y no debe retrasar el arranque.
        await self._request_pool_graph(snapshot)

        deadline = self._clock() + TURN_TIME_BUDGET
        resolved, stop = await self._resolve_queue(inputs.queue, durations, decided, inputs.names, deadline)

        tracks_by_mix = assemble_mix_tracks(planned, memory, catalog, resolved)
        now = self._clock()
        actions = publish_actions(planned, tracks_by_mix, snapshot.progress, demand, now)
        # Una radio ya regenerada en el arranque no vuelve a abrir otra generación: se llena por el final.
        actions = tuple(
            replace(action, op=OP_APPEND) if action.ref in early_refs and action.op == OP_REGENERATION else action
            for action in actions
        )
        if not similar_graph_readable(snapshot):
            # Sin grafo el Daily sólo se arma con lo conocido del usuario: regenerar uno ya publicado lo
            # empobrecería. Conserva sus canciones; la primera publicación de uno nuevo no se toca.
            actions = tuple(
                action for action in actions if not (action.op == OP_REGENERATION and action.ref[0] == DAILY)
            )
        link_held, published_daily, published_any = await self._publish(guard, actions)
        published_any = published_any or early_published
        if not link_held:
            logger.warning("generation turn aborted: link changed user=%s", user_id)
            return TurnEnd(OUTCOME_NO_CANDIDATES, False, demand, state.needs_tag_fill, None, ())
        if published_daily:
            await self._renew_recommendations(guard, inputs, resolved, actions)
        unread_graph_refs = frozenset(
            radio.ref for radio in snapshot.on_demand_radios if radio.seed.artist_key not in snapshot.radio_graph_known
        )
        end = decide_turn_end(
            planned,
            tracks_by_mix,
            snapshot.progress,
            durations,
            decided,
            demand,
            now,
            resolved_this_turn=len(resolved),
            stop=stop,
            cycle_turns_before=state.cycle_turns,
            tag_fill_requested=state.needs_tag_fill,
            published=published_any,
            unread_graph_refs=unread_graph_refs,
        )
        # Sin grafo de similares legible el plan sólo ve el Daily 1: borrar los demás sería confundir «no se puede
        # leer» con «ya no corresponden».
        if end.demand_after == DEMAND_NONE and end.keep_daily_slots and similar_graph_readable(snapshot):
            await self._publisher.remove_surplus_daily(guard, end.keep_daily_slots)
        if end.demand_after == DEMAND_NONE and inputs.seeds:
            # Un sembrado vencido sólo se borra si su semilla ya no es candidata (no si este turno no la
            # planificó), y no depende de que haya Daily publicable. Sin semillas en el perfil el plan no es fiable.
            kept_seeds = {(mix.ref[0], seed[1]) for mix in planned if (seed := seed_of(mix.ref)) is not None}
            # Tampoco se borra lo que no se puede juzgar por falta de datos (grafo sin leer, etiquetas sin cargar).
            unverifiable = unverifiable_seeded(
                snapshot.progress, Profile(inputs.seeds, frozenset(), {}), snapshot.seed_graph_known,
                snapshot.artist_tags,
            )
            await self._publisher.remove_departed_seeded(
                guard, kept_seeds | inputs.seeded_candidates | unverifiable
            )
        if end.demand_after == DEMAND_NONE:
            for ref in radios_to_close(planned, tracks_by_mix, snapshot.progress, unread_graph_refs):
                await self._publisher.close_unbuilt_radio(guard, ref)
            for ref in done_radios_to_close(planned, tracks_by_mix, snapshot.progress):
                await self._publisher.close_done_radio(guard, ref)
            if any(is_on_demand(ref) for ref in snapshot.progress):
                await self._publisher.remove_idle_radios(guard, RADIO_ON_DEMAND_IDLE_TTL)
        if demand == DEMAND_REGENERATION and end.demand_after == DEMAND_NONE:
            # La regeneracion se agoto: lo que sigue vencido no llego a `MIX_MIN_ITEMS`. Sin aplazarlo se promueve
            # de nuevo al instante. Va en el publicador (ya tiene la guarda del vinculo y el acceso a `mix`).
            await self._publisher.defer_overdue_regenerations(guard, MIX_RETRY_AFTER)
        logger.info(
            "generation turn user=%s mixes=%d candidates=%d unnamed=%d resolved=%d outcome=%s",
            user_id, len(planned), len(keys), len(unnamed), len(resolved), end.outcome,
        )
        return end

    async def _request_pool_graph(self, snapshot: GenerationSnapshot) -> None:
        """Pide a ListenBrainz el grafo de los vecinos del pool; un fallo aquí no tumba el turno."""
        if self._graph_demand_store is None:
            return
        try:
            await self._graph_demand_store.request_neighbours(snapshot.discovery_pool)  # lleva su `lock_timeout`
        except Exception as error:  # noqa: BLE001 - paso opcional: el turno sigue sin la demanda
            logger.warning("generation.pool_graph_demand_failed (%s)", type(error).__name__)

    async def _publish_materialized_radios(
        self, guard: TurnGuard, inputs: TurnInputs
    ) -> tuple[frozenset[MixRef], bool, bool]:
        """Publica las radios `on_demand` con lo que ya hay, sin red ni reserva: `(refs, guarda_vigente, publicó)`.

        Es lo que tiene `track_id` por memoria `resolved` o por catálogo (la pista de entrada, las del artista y sus
        similares ya en catálogo). Con 5 o más sale al instante; con menos no se escribe nada.
        """
        radios = [mix for mix in inputs.planned if is_on_demand(mix.ref)]
        if not radios:
            return frozenset(), True, False
        tracks = assemble_mix_tracks(radios, inputs.memory, inputs.catalog, {})
        actions = publish_actions(radios, tracks, inputs.snapshot.progress, inputs.demand, self._clock())
        link_held, _, published = await self._publish(guard, actions)
        return frozenset(action.ref for action in actions), link_held, published

    async def _resolve_queue(
        self,
        queue: tuple[tuple[MixRef, TrackKey], ...],
        durations: Mapping[TrackKey, DurationState],
        decided: set[TrackKey],
        names: Mapping[TrackKey, tuple[str, str]],
        deadline: datetime,
    ) -> tuple[dict[TrackKey, uuid.UUID], TurnStop | None]:
        """Resuelve de la cola hasta que `should_stop` pare; `decided` se amplía con lo decidido en el turno.

        Pasado `deadline` el turno termina con lo que lleve (como `ATTEMPT_LIMIT`: es un tope de trabajo del turno).
        """
        resolved: dict[TrackKey, uuid.UUID] = {}
        attempted: set[TrackKey] = set()
        last_kind: CandidateOutcomeKind | None = None
        while True:
            target = next_to_resolve(queue, durations, decided, attempted)
            if target is None:
                return resolved, should_stop(last_kind, len(attempted), queue_exhausted=True)
            if self._clock() >= deadline:
                return resolved, TurnStop.ATTEMPT_LIMIT
            attempted.add(target.key)
            artist_name, title = names[target.key]
            outcome = await self._resolve_waiting_for_spacing(
                MixCandidate(target.key, artist_name, title, target.duration_s), deadline
            )
            last_kind = outcome.kind
            if outcome.kind is CandidateOutcomeKind.RESOLVED and outcome.track_id is not None:
                resolved[target.key] = outcome.track_id
                decided.add(target.key)
            elif outcome.kind in (CandidateOutcomeKind.REJECTED, CandidateOutcomeKind.NO_MATCH):
                decided.add(target.key)
            stop = should_stop(last_kind, len(attempted))
            if stop is not None:
                return resolved, stop

    async def _resolve_waiting_for_spacing(self, candidate: MixCandidate, deadline: datetime) -> CandidateOutcome:
        """Resuelve un candidato esperando dentro del turno el espaciado mínimo entre reservas.

        La espera es lo que el servidor dice que falta, con tope en el propio intervalo. Si tras varias esperas
        otro worker sigue ganando la reserva, se trata como presupuesto agotado para no quedar atado al turno.
        """
        for attempt in range(MAX_SPACING_WAITS + 1):
            outcome = await self._resolve(candidate, jitter_fraction=self._jitter())
            if outcome.kind is not CandidateOutcomeKind.SPACING:
                return outcome
            if self._clock() >= deadline:
                # Sin tiempo para esperar: se devuelve `SPACING` tal cual (ni decidido ni resuelto) y el bucle acaba.
                return outcome
            if attempt < MAX_SPACING_WAITS:
                await self._sleep(min(outcome.wait_seconds, YTM_BACKGROUND_MIN_INTERVAL_SECONDS))
        return CandidateOutcome(CandidateOutcomeKind.NO_BUDGET)

    async def _renew_recommendations(
        self,
        guard: TurnGuard,
        inputs: TurnInputs,
        resolved: Mapping[TrackKey, uuid.UUID],
        actions: tuple[PublishAction, ...],
    ) -> None:
        """Quick picks y Because tras publicar un Daily. La publicación ya está confirmada: si esto falla, el turno
        sigue y registra lo publicado; la excepción queda en el log con su tipo, nunca con su mensaje.

        Sin grafo de similares legible no se recalcula nada: las dos listas se apoyan en él y renovarlas con lo
        poco que queda sólo borraría lo que ya había."""
        if not similar_graph_readable(inputs.snapshot):
            return
        try:
            await self._renew_quick_picks(guard, inputs, resolved, actions)
            await self._renew_because(guard, inputs)
        except Exception as error:  # noqa: BLE001 - no se deshace lo publicado
            logger.error("generation turn: recommendations renewal failed (%s)", type(error).__name__)

    async def _renew_quick_picks(
        self,
        guard: TurnGuard,
        inputs: TurnInputs,
        resolved: Mapping[TrackKey, uuid.UUID],
        actions: tuple[PublishAction, ...],
    ) -> None:
        """Recalcula las Quick picks al terminar un turno que publicó algún Daily. Sin resoluciones nuevas."""
        if self._recommendation_store is None:
            return
        planned_daily = [
            (*mix.candidates, *mix.fill_candidates) for mix in inputs.planned if mix.ref[0] == DAILY
        ]
        track_ids: dict[TrackKey, uuid.UUID] = {}
        for key in dict.fromkeys(key for queue in planned_daily for key in queue):
            track_id = track_id_of(key, inputs.memory, inputs.catalog, resolved)
            if track_id is not None:
                track_ids[key] = track_id
        published = {track_id for action in actions for track_id in action.track_ids}
        published.update(
            track_ids[key] for keys in inputs.snapshot.published_tracks.values() for key in keys if key in track_ids
        )
        store = self._recommendation_store
        picks = select_quick_picks(
            planned_daily,
            track_ids,
            await store.tracks_with_audio(set(track_ids.values())),
            published,
            await store.previous_quick_picks(guard.user_id),
        )
        await store.save_quick_picks(guard, picks)

    async def _renew_because(self, guard: TurnGuard, inputs: TurnInputs) -> None:
        """Recalcula «Because you played X» junto a las Quick picks. Sin búsquedas: sólo álbumes del catálogo."""
        if self._recommendation_store is None:
            return
        store = self._recommendation_store
        user_id = guard.user_id
        since = self._clock() - timedelta(days=BECAUSE_WINDOW_DAYS)
        use_history = await self._profile_store.read_use_listening_history(user_id)
        plays = await store.artist_plays_30d(user_id, since, use_listening_history=use_history)
        similar = inputs.snapshot.similar
        seed = choose_seed(inputs.seeds, similar, plays, await store.previous_because_seed(user_id))
        if seed is None:
            await store.save_because(guard, "", "", ())
            return
        albums = await store.albums_of_artists(candidate_artist_keys(seed.artist_key, similar))
        await store.save_because(guard, seed.artist_key, seed.name, select_albums(seed.artist_key, similar, albums))

    async def _publish(
        self, guard: TurnGuard, actions: tuple[PublishAction, ...]
    ) -> tuple[bool, bool, bool]:
        """Publica en orden. Devuelve `(guarda_vigente, publicó_algún_daily, publicó_algo)`.

        La primera es `False` en cuanto el vínculo ya no casa (guarda cambiada), y entonces no se sigue. Un mix que
        ya no existe (borrado entre la lectura y la publicación) no es eso: se salta y se sigue con los demás.
        """
        published_daily = False
        published_any = False
        for action in actions:
            if action.op == OP_INITIAL:
                result = await self._publisher.publish_initial(
                    guard, action.ref, action.track_ids, jitter_fraction=self._jitter(),
                    presentation=action.presentation,
                )
            elif action.op == OP_REGENERATION:
                result = await self._publisher.publish_regeneration(
                    guard, action.ref, action.track_ids, jitter_fraction=self._jitter(),
                    presentation=action.presentation,
                )
            else:
                result = await self._publisher.append(guard, action.ref, action.track_ids)
            if result.link_lost:
                return False, published_daily, published_any
            published_any = published_any or result.published
            published_daily = published_daily or (result.published and action.ref[0] == DAILY)
        return True, published_daily, published_any
