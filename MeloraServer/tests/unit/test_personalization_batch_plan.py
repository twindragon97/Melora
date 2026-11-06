"""Planificador puro de la tanda (M23b S7e, spec m23b-generation §3.2 a §3.5)."""

from __future__ import annotations

import pytest

from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY, plan_batch
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.profile import Profile, Seed


def _seed(key: str, weight: int) -> Seed:
    return Seed(artist_key=key, name=key, weight=weight, can_expand=True)


def _tracks(count: int = 30) -> list[TopTrack]:
    return [TopTrack(title=f"T{rank}", title_key=f"t{rank}", rank=rank) for rank in range(1, count + 1)]


def _world() -> tuple[Profile, dict, dict]:
    """Dos estilos (rock: r1 r2; jazz: j1 j2) que comparten un similar fuerte `x` con material propio."""
    graph: dict[str, dict[str, float]] = {}
    for prefix, members in (("rock", ["r1", "r2"]), ("jazz", ["j1", "j2"])):
        similars = {f"{prefix}-s{i}": 0.5 for i in range(6)} | {"x": 0.9}
        for member in members:
            graph[member] = dict(similars)
    seeds = (_seed("r1", 50), _seed("r2", 40), _seed("j1", 30), _seed("j2", 20))
    profile = Profile(seeds=seeds, known_tracks=frozenset(), track_familiarity={})
    top = {key: _tracks() for key in ("r1", "r2", "j1", "j2", "x")}
    top.update({f"{p}-s{i}": _tracks() for p in ("rock", "jazz") for i in range(6)})
    return profile, graph, top


def _plan(profile, graph, top, **kwargs):
    return plan_batch(
        profile,
        graph,
        top,
        kwargs.pop("excluded", {"r1", "r2", "j1", "j2"}),
        recent_tracks=kwargs.pop("recent_tracks", {}),
        recent_artists=kwargs.pop("recent_artists", frozenset()),
        published_tracks=kwargs.pop("published_tracks", {}),
        # Estas pruebas son de los tres mixes antiguos; Artist tiene las suyas en `test_artist_mix.py`.
        artist_mix_max=kwargs.pop("artist_mix_max", 0),
    )


def test_assignment_order_is_daily_by_slot_then_discovery_then_deep_cuts():
    plan = _plan(*_world())
    assert [mix.ref for mix in plan] == [(DAILY, 1), (DAILY, 2), (DISCOVERY, 0), (DEEP_CUTS, 0)]
    assert all(mix.candidates for mix in plan)


def test_candidate_target_lengthens_each_queue_beyond_the_25_slots():
    profile, graph, top = _world()
    short = plan_batch(profile, graph, top, set(), recent_tracks={}, recent_artists=frozenset(),
                       published_tracks={}, candidate_target=25, artist_mix_max=0)
    long = plan_batch(profile, graph, top, set(), recent_tracks={}, recent_artists=frozenset(),
                      published_tracks={}, candidate_target=40, artist_mix_max=0)
    assert all(len(mix.candidates) <= 25 for mix in short)
    # Deep Cuts se queda corto por material (puestos 11-50 de 30 pistas); los demás pasan de 25.
    assert all(len(mix.candidates) > 25 for mix in long if mix.ref[0] != DEEP_CUTS)
    assert all(len(mix.candidates) <= 40 for mix in long)


def test_daily_carry_their_group_seed_keys_and_others_do_not():
    plan = _plan(*_world())
    assert plan[0].group_seed_keys == ("r1", "r2")
    assert plan[1].group_seed_keys == ("j1", "j2")
    assert plan[2].group_seed_keys == () and plan[3].group_seed_keys == ()


def test_at_most_one_track_in_common_between_any_two_mixes():
    plan = _plan(*_world())
    for index, left in enumerate(plan):
        for right in plan[index + 1 :]:
            assert len(set(left.candidates) & set(right.candidates)) <= 1, (left.ref, right.ref)
    # El caso que cuenta: los dos Daily querían las pistas de `x`.
    assert len(set(plan[0].candidates) & set(plan[1].candidates)) <= 1


def test_at_most_one_track_in_common_with_published_mixes():
    profile, graph, top = _world()
    published_deep = {(DEEP_CUTS, 0): {("r1", f"t{rank}") for rank in range(1, 11)}}
    plan = _plan(profile, graph, top, published_tracks=published_deep)
    for mix in plan:
        if mix.ref != (DEEP_CUTS, 0):
            assert len(set(mix.candidates) & published_deep[(DEEP_CUTS, 0)]) <= 1, mix.ref


def test_published_of_the_same_mix_does_not_block_its_replacement():
    profile, graph, top = _world()
    free = _plan(profile, graph, top)
    own = {(DAILY, 1): set(free[0].candidates)}
    again = _plan(profile, graph, top, published_tracks=own)
    assert again[0].candidates == free[0].candidates


def test_no_seeds_gives_no_mixes():
    empty = Profile(seeds=(), known_tracks=frozenset(), track_familiarity={})
    assert _plan(empty, {}, {}) == ()


def test_recent_tracks_go_only_to_their_own_mix():
    profile, graph, top = _world()
    base = _plan(profile, graph, top)
    recent = {(DEEP_CUTS, 0): frozenset(base[3].candidates[:5])}
    plan = _plan(profile, graph, top, recent_tracks=recent)
    assert plan[:3] == base[:3]
    assert plan[3].candidates != base[3].candidates


def test_plan_batch_default_excluded_changes_nothing() -> None:
    import inspect

    from melora.personalization.batch_plan import plan_batch

    assert inspect.signature(plan_batch).parameters["excluded"].default == frozenset()


def _plan_with_excluded(excluded):
    profile, graph, top = _world()
    return plan_batch(profile, graph, top, {"r1", "r2", "j1", "j2"}, recent_tracks={},
                      recent_artists=frozenset(), published_tracks={}, excluded=excluded)


@pytest.mark.parametrize("index", [0, 2, 3], ids=["daily", "discovery", "deep_cuts"])
def test_plan_batch_excluded_head_key_leaves_the_mix_and_the_next_takes_its_place(index) -> None:
    base = _plan_with_excluded(frozenset())
    head = base[index].candidates[0]

    plan = _plan_with_excluded({head})

    assert head not in plan[index].candidates
    assert len(plan[index].candidates) == len(base[index].candidates)


def test_seeded_candidates_includes_selected_artists_and_excludes_the_rest() -> None:
    from melora.personalization.batch_plan import seeded_candidates
    from melora.personalization.profile import Profile, Seed

    seeds = tuple(Seed(f"s{n}", f"S{n}", 100 - n, True) for n in range(5))
    similar = {seed.artist_key: {f"{seed.artist_key}-sim{m}": 0.9 for m in range(6)} for seed in seeds}
    profile = Profile(seeds=seeds, known_tracks=frozenset(), track_familiarity={})

    candidates = seeded_candidates(profile, similar, {}, {"s3": 5}, held_radio_seed=None, previous_radio_seed=None)

    artists = {key for kind, key in candidates if kind == "artist"}
    assert artists == {"s0", "s1", "s2"}
    assert ("artist", "s3") not in candidates and ("genre", "s0") not in candidates
    radios = {key for kind, key in candidates if kind == "radio"}
    assert radios == {"s3"}


def _unverifiable(refs, *, graph_known=(), tags=None, profile_keys=("s0",)):
    from melora.personalization.batch_plan import unverifiable_seeded
    from melora.personalization.profile import Profile, Seed

    seeds = tuple(Seed(key, key, 10, True) for key in profile_keys)
    profile = Profile(seeds=seeds, known_tracks=frozenset(), track_familiarity={})
    return unverifiable_seeded(refs, profile, graph_known, tags or {})


@pytest.mark.parametrize("kind", ["artist", "radio"])
def test_unverifiable_seeded_protects_a_profile_seed_whose_graph_was_never_read(kind) -> None:
    from melora.personalization.batch_plan import seeded_ref

    assert _unverifiable([seeded_ref(kind, "system", "s0")]) == {(kind, "s0")}


@pytest.mark.parametrize("kind", ["artist", "radio"])
def test_unverifiable_seeded_lets_go_when_the_graph_is_known_or_the_seed_left_the_profile(kind) -> None:
    from melora.personalization.batch_plan import seeded_ref

    ref = seeded_ref(kind, "system", "s0")
    assert _unverifiable([ref], graph_known={"s0"}) == frozenset()
    assert _unverifiable([ref], profile_keys=("other",)) == frozenset()


def test_unverifiable_seeded_protects_genres_only_while_no_seed_has_tags() -> None:
    from melora.personalization.batch_plan import seeded_ref

    ref = seeded_ref("genre", "system", "rock")
    assert _unverifiable([ref], tags={"s0": ()}) == {("genre", "rock")}
    assert _unverifiable([ref], tags={"s0": (object(),)}) == frozenset()


def test_unverifiable_seeded_ignores_classic_and_on_demand_mixes() -> None:
    from melora.personalization.batch_plan import DAILY, seeded_ref

    refs = [(DAILY, 1), seeded_ref("radio", "on_demand", "s0")]
    assert _unverifiable(refs) == frozenset()
