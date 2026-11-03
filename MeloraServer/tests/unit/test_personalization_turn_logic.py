"""Decisiones puras de un turno de generación (M23b S12d)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY, PlannedMix
from melora.personalization.candidate_memory import MemoryHit, NoDuration, Seconds, Unqueried
from melora.personalization.candidate_resolver import CandidateOutcomeKind as Kind
from melora.personalization.turn_logic import (
    MIX_RETRY_AFTER,
    OP_APPEND,
    OP_INITIAL,
    OP_REGENERATION,
    TurnStop,
    assemble_mix_tracks,
    decide_turn_end,
    next_to_resolve,
    publish_actions,
    should_stop,
)
from melora.personalization.turn_queue import MixProgress


def key(n: int) -> tuple[str, str]:
    return ("artist", f"t{n}")


def ids(n: int) -> tuple[uuid.UUID, ...]:
    return tuple(uuid.UUID(int=i + 1) for i in range(n))


def mix(kind: str, slot: int, n: int) -> PlannedMix:
    offset = {DAILY: 0, DISCOVERY: 1000, DEEP_CUTS: 2000}[kind] + slot * 100
    return PlannedMix((kind, slot), tuple(key(offset + i) for i in range(n)))


NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
DAILY1 = (DAILY, 1)
DISC = (DISCOVERY, 0)
DEEP = (DEEP_CUTS, 0)
NEVER = MixProgress(published=False, filled=0)
HAS_ROW = MixProgress(published=True, filled=5)


# --- ensamblado -----------------------------------------------------------------------------------------------


def test_assemble_respects_order_dedups_by_track_id_and_cuts_at_25():
    planned = [PlannedMix(DAILY1, tuple(key(i) for i in range(40)))]
    same = uuid.UUID(int=999)
    memory = {key(0): MemoryHit("resolved", same), key(1): MemoryHit("no_match", None)}
    catalog = {key(2): same, key(3): uuid.UUID(int=3)}
    now = {key(1): uuid.UUID(int=1), **{key(i): uuid.UUID(int=100 + i) for i in range(4, 40)}}
    result = assemble_mix_tracks(planned, memory, catalog, now)[DAILY1]
    assert result[0] == same  # R0 en su sitio
    assert result[1] == uuid.UUID(int=1)  # resuelto en el turno, aunque la memoria diga no_match
    assert result[2] == uuid.UUID(int=3)  # key(2) duplica `same` y no entra
    assert len(result) == 25
    assert len(set(result)) == 25


def test_assemble_skips_candidates_without_track_id():
    planned = [PlannedMix(DAILY1, (key(0), key(1)))]
    memory = {key(0): MemoryHit("rejected", None)}
    assert assemble_mix_tracks(planned, memory, {}, {}) == {DAILY1: ()}


# --- operación del publicador ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("progress", "demand", "n_tracks", "op"),
    [
        (NEVER, "initial", 12, OP_INITIAL),
        (NEVER, "initial", 11, None),
        (HAS_ROW, "filling", 3, OP_APPEND),
        (HAS_ROW, "initial", 3, OP_APPEND),
        (HAS_ROW, "regeneration", 12, OP_REGENERATION),
        (HAS_ROW, "regeneration", 11, None),  # se conserva lo anterior
        (NEVER, "regeneration", 12, OP_INITIAL),  # Daily con slot nuevo en una regeneración
        (HAS_ROW, "none", 25, None),
    ],
)
def test_publish_operation_table(progress, demand, n_tracks, op):
    planned = [PlannedMix(DAILY1, ())]
    actions = publish_actions(planned, {DAILY1: ids(n_tracks)}, {DAILY1: progress}, demand, NOW)
    assert [a.op for a in actions] == ([op] if op else [])
    if op:
        assert actions[0].track_ids == ids(n_tracks)


def test_publish_missing_progress_row_is_initial():
    actions = publish_actions([PlannedMix(DAILY1, ())], {DAILY1: ids(12)}, {}, "initial", NOW)
    assert actions[0].op == OP_INITIAL


def test_regeneration_only_for_due_mixes_and_the_rest_fill_at_the_end():
    """H2: con tres mixes vencidos, el ya regenerado (plazo en el futuro) crece por el final y los otros dos se regeneran."""
    planned = [PlannedMix((DAILY, slot), ()) for slot in (1, 2, 3)]
    tracks = {mix.ref: ids(12) for mix in planned}
    progress = {
        (DAILY, 1): MixProgress(True, 12, NOW + timedelta(hours=24)),  # regenerado en un turno anterior
        (DAILY, 2): MixProgress(True, 25, NOW - timedelta(minutes=1)),
        (DAILY, 3): MixProgress(True, 25, NOW),
    }
    actions = publish_actions(planned, tracks, progress, "regeneration", NOW)
    assert [(a.ref[1], a.op) for a in actions] == [(1, OP_APPEND), (2, OP_REGENERATION), (3, OP_REGENERATION)]


# --- bucle de resolución --------------------------------------------------------------------------------------


def test_next_to_resolve_skips_unqueried_and_no_duration():
    queue = [(DAILY1, key(0)), (DAILY1, key(1)), (DAILY1, key(2)), (DAILY1, key(3))]
    durations = {key(0): Unqueried(), key(1): NoDuration(), key(3): Seconds(200)}
    target = next_to_resolve(queue, durations, decided=set(), attempted_this_turn=set())
    assert (target.key, target.duration_s) == (key(3), 200)  # key(2) ausente = Unqueried


def test_next_to_resolve_skips_decided_and_attempted_and_ends_with_none():
    queue = [(DAILY1, key(0)), (DAILY1, key(1))]
    durations = {key(0): Seconds(100), key(1): Seconds(100)}
    assert next_to_resolve(queue, durations, {key(0)}, {key(1)}) is None


@pytest.mark.parametrize(
    ("last", "attempts", "exhausted", "expected"),
    [
        (Kind.NO_BUDGET, 1, False, TurnStop.BUDGET_EXHAUSTED),
        (Kind.RATE_LIMITED, 1, False, TurnStop.PROVIDER_DOWN),
        (Kind.RESOLVED, 10, False, TurnStop.ATTEMPT_LIMIT),
        (Kind.NO_MATCH, 9, True, TurnStop.QUEUE_EXHAUSTED),
        (Kind.TRANSIENT, 3, False, None),
        (Kind.TRANSIENT, 9, False, None),
        (Kind.TRANSIENT, 10, False, TurnStop.ATTEMPT_LIMIT),  # cuenta para los 10
        (None, 0, False, None),
    ],
)
def test_should_stop_table(last, attempts, exhausted, expected):
    assert should_stop(last, attempts, queue_exhausted=exhausted) is expected


# --- fin de turno ---------------------------------------------------------------------------------------------


def end(planned, tracks, progress, durations, decided, demand="initial", **kwargs):
    options = {
        "resolved_this_turn": 0,
        "stop": None,
        "cycle_turns_before": 0,
        "tag_fill_requested": False,
    }
    options.update(kwargs)
    # Por defecto, lo planificado se da por publicado; las pruebas de R2-H3 lo fijan a mano.
    options.setdefault("published", bool(publish_actions(planned, tracks, progress, demand, NOW)))
    return decide_turn_end(planned, tracks, progress, durations, decided, demand, NOW, **options)


def test_dm63_awaiting_duration_when_nothing_resolved_and_all_pending_unqueried():
    planned = [mix(DAILY, 1, 5)]
    result = end(planned, {DAILY1: ()}, {}, {}, decided=set())
    assert result.outcome == "awaiting_duration"
    assert result.counts_toward_cycle is False


def test_dm63_not_awaiting_when_something_was_resolved():
    planned = [mix(DAILY, 1, 5)]
    result = end(planned, {DAILY1: ()}, {}, {}, decided=set(), resolved_this_turn=1)
    assert result.outcome == "no_candidates"
    assert result.counts_toward_cycle is True


def test_dm63_not_awaiting_when_a_pending_candidate_has_duration():
    planned = [mix(DAILY, 1, 2)]
    durations = {planned[0].candidates[0]: Seconds(100)}
    result = end(planned, {DAILY1: ()}, {}, durations, decided=set())
    assert result.outcome == "no_candidates"
    assert result.counts_toward_cycle is True


def test_stop_reasons_become_outcomes_when_nothing_is_published():
    planned = [mix(DAILY, 1, 5)]
    durations = {key(i): Seconds(100) for i in range(5)}
    budget = end(planned, {DAILY1: ()}, {}, durations, set(), stop=TurnStop.BUDGET_EXHAUSTED)
    down = end(planned, {DAILY1: ()}, {}, durations, set(), stop=TurnStop.PROVIDER_DOWN)
    assert (budget.outcome, down.outcome) == ("budget_exhausted", "provider_down")


def test_published_wins_over_stop_reason():
    planned = [mix(DAILY, 1, 40)]
    result = end(planned, {DAILY1: ids(12)}, {}, {}, set(), stop=TurnStop.PROVIDER_DOWN)
    assert result.outcome == "published"
    assert result.demand_after == "initial"  # hay candidatos pendientes: el ciclo sigue


def test_cycle_ends_with_demand_none_and_keeps_publishable_dailies():
    planned = [mix(DAILY, 1, 40), mix(DAILY, 2, 40), mix(DISCOVERY, 0, 40)]
    tracks = {(DAILY, 1): ids(25), (DAILY, 2): ids(12), (DISCOVERY, 0): ids(25)}
    decided = set(planned[1].candidates)
    result = end(planned, tracks, {}, {}, decided)
    assert result.demand_after == "none"
    assert result.keep_daily_slots == (1, 2)
    assert result.needs_tag_fill is False


def test_cycle_ends_when_all_fully_decided_with_one_published():
    planned = [mix(DAILY, 1, 3), mix(DISCOVERY, 0, 3)]
    tracks = {DAILY1: ids(2), DISC: ids(2)}
    decided = {k for m in planned for k in m.candidates}
    # Con el relleno agotado (turno 6): antes, dos mixes cortos no cierran el ciclo.
    result = end(
        planned, tracks, {DAILY1: HAS_ROW}, {}, decided, demand="filling",
        tag_fill_requested=True, cycle_turns_before=5,
    )
    assert result.demand_after == "none"
    assert result.keep_daily_slots == (1,)


def test_requested_fill_without_candidates_waits_until_turn_six_and_counts_the_turns():
    planned = [mix(DAILY, 1, 40), mix(DISCOVERY, 0, 5)]
    tracks = {DAILY1: ids(25), DISC: ids(4)}
    decided = set(planned[1].candidates) | set(planned[0].candidates)
    waiting = end(planned, tracks, {}, {}, decided, tag_fill_requested=True, cycle_turns_before=1)
    exhausted = end(planned, tracks, {}, {}, decided, tag_fill_requested=True, cycle_turns_before=5)
    assert (waiting.demand_after, waiting.needs_tag_fill) == ("initial", True)
    assert waiting.outcome != "awaiting_duration"
    assert waiting.counts_toward_cycle is True  # si no contara, el tope de 6 no llegaría nunca
    assert exhausted.demand_after == "none"


def test_short_discovery_asks_for_fill_even_if_a_daily_is_full():
    planned = [mix(DAILY, 1, 40), mix(DISCOVERY, 0, 5)]
    tracks = {DAILY1: ids(25), DISC: ids(4)}
    decided = set(planned[1].candidates) | set(planned[0].candidates)
    result = end(planned, tracks, {}, {}, decided)
    assert result.demand_after != "none"
    assert result.needs_tag_fill is True


def test_short_mix_exhausts_at_six_turns_even_if_another_mix_has_twelve():
    discovery = mix(DISCOVERY, 0, 5)
    discovery = PlannedMix(discovery.ref, discovery.candidates, fill_candidates=(key(9001),))
    daily = mix(DAILY, 1, 12)
    planned = [daily, discovery]
    tracks = {DAILY1: ids(12), DISC: ids(4)}
    decided = set(discovery.candidates) | set(daily.candidates)
    durations = {key(9001): Seconds(100)}  # con el relleno por duración el turno no sería «awaiting» (DM-63)
    early = end(planned, tracks, {}, durations, decided, cycle_turns_before=3, tag_fill_requested=True)
    late = end(planned, tracks, {}, durations, decided, cycle_turns_before=5, tag_fill_requested=True)
    assert (early.demand_after, early.needs_tag_fill) == ("initial", True)
    # El Daily ya tiene 12 y eso no debe librar al Discovery del tope de 6 turnos.
    assert (late.demand_after, late.needs_tag_fill) == ("none", False)
    assert late.keep_daily_slots == (1,)


def test_unqueried_after_duration_skip_does_not_count_as_awaiting_when_queue_reaches_a_later_one():
    from melora.personalization.turn_queue import candidate_queue

    candidates = tuple(key(i) for i in range(14))
    planned = [PlannedMix(DAILY1, candidates)]
    durations = {key(13): Seconds(200)}
    queue = candidate_queue(planned, {}, set(), durations)
    target = next_to_resolve(queue, durations, set(), set())
    assert target is not None and target.key == key(13)
    result = end(planned, {DAILY1: ()}, {}, durations, set(), resolved_this_turn=0)
    assert result.outcome != "awaiting_duration"


def test_unqueried_candidates_keep_the_cycle_open():
    planned = [mix(DAILY, 1, 3)]
    result = end(planned, {DAILY1: ids(1)}, {DAILY1: HAS_ROW}, {}, {planned[0].candidates[0]}, demand="filling")
    assert result.demand_after == "filling"


def test_regeneration_ends_after_six_turns():
    planned = [mix(DAILY, 1, 40)]
    progress = {DAILY1: HAS_ROW}
    open_ = end(planned, {DAILY1: ids(12)}, progress, {}, set(), "regeneration", cycle_turns_before=4, resolved_this_turn=1)
    closed = end(planned, {DAILY1: ids(12)}, progress, {}, set(), "regeneration", cycle_turns_before=5, resolved_this_turn=1)
    assert (open_.demand_after, closed.demand_after) == ("regeneration", "none")


def test_tag_fill_is_requested_for_short_fully_decided_daily():
    planned = [mix(DAILY, 1, 3)]
    result = end(planned, {DAILY1: ids(2)}, {}, {}, set(planned[0].candidates))
    assert result.needs_tag_fill is True
    assert result.demand_after == "initial"
    assert result.retry_after is None


def test_tag_fill_is_requested_for_short_discovery_while_others_pending():
    planned = [mix(DAILY, 1, 40), mix(DISCOVERY, 0, 2)]
    result = end(planned, {DAILY1: ids(12), DISC: ids(1)}, {}, {}, set(planned[1].candidates))
    assert result.needs_tag_fill is True


def test_exhaustion_at_six_turns_without_twelve_and_nothing_published_retries_in_24h():
    planned = [mix(DAILY, 1, 3)]
    decided = set(planned[0].candidates)
    result = end(
        planned, {DAILY1: ids(2)}, {}, {}, decided, cycle_turns_before=5, tag_fill_requested=True
    )
    assert result.retry_after == MIX_RETRY_AFTER
    assert result.demand_after == "initial"
    assert result.needs_tag_fill is False
    assert result.keep_daily_slots == ()


def test_exhaustion_with_something_already_published_keeps_it_and_finishes():
    planned = [mix(DAILY, 1, 3)]
    decided = set(planned[0].candidates)
    result = end(
        planned,
        {DAILY1: ids(2)},
        {DAILY1: HAS_ROW},
        {},
        decided,
        "regeneration",
        cycle_turns_before=5,
        tag_fill_requested=True,
    )
    assert result.demand_after == "none"
    assert result.retry_after is None
    assert result.keep_daily_slots == (1,)


def test_short_deep_cuts_does_not_ask_for_fill_nor_block_the_cycle():
    planned = [mix(DAILY, 1, 40), mix(DEEP_CUTS, 0, 2)]
    tracks = {DAILY1: ids(25), DEEP: ids(1)}
    decided = set(planned[1].candidates)
    result = end(planned, tracks, {}, {}, decided)
    assert result.needs_tag_fill is False
    assert result.demand_after == "none"
    short_alone = end([planned[1]], {DEEP: ids(1)}, {}, {}, decided)
    assert short_alone.needs_tag_fill is False
    assert short_alone.demand_after == "none"


# --- mix publicado y lleno -------------------------------------------------------------------------------------


def _full_progress(due_at):
    return MixProgress(published=True, filled=0, due_at=due_at, full=True)


def test_published_full_mixes_are_done_even_if_this_turn_plan_is_short_and_undecided():
    planned = [mix(DAILY, 1, 150), mix(DISCOVERY, 0, 150)]
    tracks = {DAILY1: ids(10), DISC: ids(10)}
    progress = {DAILY1: _full_progress(NOW + timedelta(days=1)), DISC: _full_progress(NOW + timedelta(days=1))}
    result = end(planned, tracks, progress, {}, decided=set(), demand="initial")
    assert result.demand_after == "none"


def test_dm63_ignores_settled_mixes_that_the_queue_leaves_out():
    # Un Daily vencido con todo `Unqueried` y un Discovery asentado con una clave con duración: la cola sólo
    # ofrece el primero, así que el turno vacío es DM-63 y no cuenta para el ciclo.
    planned = [mix(DAILY, 1, 5), mix(DISCOVERY, 0, 5)]
    tracks = {DAILY1: (), DISC: ids(10)}
    progress = {DISC: _full_progress(NOW + timedelta(days=1))}
    durations = {planned[1].candidates[0]: Seconds(100)}
    result = end(planned, tracks, progress, durations, decided=set(), demand="regeneration", published=False)
    assert result.outcome == "awaiting_duration"
    assert result.counts_toward_cycle is False


def test_regeneration_with_a_due_full_mix_is_not_done():
    planned = [mix(DAILY, 1, 150), mix(DISCOVERY, 0, 150)]
    tracks = {DAILY1: ids(10), DISC: ids(10)}
    progress = {DAILY1: _full_progress(NOW - timedelta(minutes=1)), DISC: _full_progress(NOW + timedelta(days=1))}
    result = end(planned, tracks, progress, {}, decided=set(), demand="regeneration")
    assert result.demand_after == "regeneration"
