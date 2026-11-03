from datetime import datetime, timedelta

from melora.personalization.batch_plan import PlannedMix
from melora.personalization.candidate_memory import Seconds
from melora.personalization.turn_logic import next_to_resolve
from melora.personalization.turn_queue import (
    MIX_MIN_ITEMS,
    MIX_TARGET_ITEMS,
    MixProgress,
    candidate_queue,
    wanted_track_durations,
)

NOW = datetime(2026, 11, 2)


def keys(prefix: str, count: int) -> tuple[tuple[str, str], ...]:
    return tuple((prefix, f"t{i}") for i in range(count))


def mix(kind: str, slot: int, candidates) -> PlannedMix:
    return PlannedMix((kind, slot), tuple(candidates))


def test_never_published_first_and_only_up_to_min_in_first_pass():
    old = mix("daily", 1, keys("a", 30))
    fresh = mix("daily", 2, keys("b", 30))
    progress = {
        old.ref: MixProgress(True, 0, NOW - timedelta(days=9)),
        fresh.ref: MixProgress(False, 0),
    }
    queue = candidate_queue([old, fresh], progress, set())
    assert [ref for ref, _ in queue[:MIX_MIN_ITEMS]] == [fresh.ref] * MIX_MIN_ITEMS
    assert queue[MIX_MIN_ITEMS][0] == fresh.ref  # segunda pasada: nunca publicado antes que vencido
    assert len(queue) == 2 * MIX_TARGET_ITEMS


def test_second_pass_completes_to_target_by_priority_and_due_date():
    never = mix("daily", 1, keys("n", 30))
    recent = mix("daily", 2, keys("r", 30))
    overdue = mix("daily", 3, keys("o", 30))
    progress = {
        never.ref: MixProgress(False, 0),
        recent.ref: MixProgress(True, 20, NOW),
        overdue.ref: MixProgress(True, 20, NOW - timedelta(days=5)),
    }
    queue = candidate_queue([never, recent, overdue], progress, set())
    refs = [ref for ref, _ in queue]
    assert refs.count(never.ref) == MIX_TARGET_ITEMS
    assert refs[MIX_MIN_ITEMS + (MIX_TARGET_ITEMS - MIX_MIN_ITEMS):] == [overdue.ref] * 5 + [recent.ref] * 5


def test_repeated_track_appears_once_in_first_mix():
    shared = ("x", "shared")
    first = mix("daily", 1, [shared, ("a", "1")])
    second = mix("daily", 2, [shared, ("b", "1")])
    queue = candidate_queue([first, second], {}, set())
    assert queue == ((first.ref, shared), (first.ref, ("a", "1")), (second.ref, ("b", "1")))


def test_decided_do_not_come_out():
    first = mix("daily", 1, keys("a", 3))
    queue = candidate_queue([first], {}, {("a", "t1")})
    assert [key for _, key in queue] == [("a", "t0"), ("a", "t2")]


def test_unqueried_candidates_do_not_consume_slots_so_a_later_one_with_duration_enters():
    # Los 29 primeros, ausentes = Unqueried: con hueco por cada uno, el último no entraría ni a 25.
    first = mix("daily", 1, keys("a", 30))
    last = ("a", "t29")
    durations = {last: Seconds(200)}
    queue = candidate_queue([first], {}, set(), durations)
    assert last in [key for _, key in queue]
    target = next_to_resolve(queue, durations, set(), set())
    assert target is not None and target.key == last
    # La petición de duraciones sigue el orden de la lista: primero los Unqueried.
    assert wanted_track_durations(queue, {last}) == keys("a", 20)


def test_without_durations_map_every_candidate_takes_a_slot():
    first = mix("daily", 1, keys("a", 30))
    assert len(candidate_queue([first], {}, set())) == MIX_TARGET_ITEMS


def test_full_mix_contributes_nothing():
    full = mix("daily", 1, keys("a", 5))
    queue = candidate_queue([full], {full.ref: MixProgress(True, MIX_TARGET_ITEMS, NOW)}, set())
    assert queue == ()


def test_wanted_durations_first_twenty_without_current_duration_in_queue_order():
    queue = tuple((("daily", 1), key) for key in keys("a", 30))
    with_duration = {("a", "t0"), ("a", "t5")}
    wanted = wanted_track_durations(queue, with_duration)
    expected = tuple(key for key in keys("a", 30) if key not in with_duration)[:20]
    assert wanted == expected
    assert len(wanted) == 20


def test_tracks_with_duration_are_not_requested():
    queue = tuple((("daily", 1), key) for key in keys("a", 3))
    assert wanted_track_durations(queue, set(keys("a", 3))) == ()


def test_queue_skips_published_full_mix_except_when_regeneration_is_due():
    full = mix("daily", 1, keys("a", 30))
    state = MixProgress(True, 0, NOW + timedelta(days=1), full=True)
    assert candidate_queue([full], {full.ref: state}, set(), demand="initial", now=NOW) == ()
    assert candidate_queue([full], {full.ref: state}, set(), demand="regeneration", now=NOW) == ()
    due = MixProgress(True, 0, NOW - timedelta(days=1), full=True)
    assert len(candidate_queue([full], {full.ref: due}, set(), demand="regeneration", now=NOW)) == MIX_TARGET_ITEMS
    assert len(candidate_queue([full], {full.ref: due}, set(), demand="initial", now=NOW)) == 0
