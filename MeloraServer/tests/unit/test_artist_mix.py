"""Artist mix."""

from __future__ import annotations

from datetime import UTC, datetime
import uuid

from melora.personalization.artist_mix import select_artist_mix, select_artist_seeds
from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY, plan_batch, seeded_ref
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.mix_models import MixPresentation
from melora.personalization.graph_provider_access import LASTFM, LISTENBRAINZ
from melora.personalization.profile import Profile, Seed
from melora.personalization.scoring import ProviderSimilar
from melora.personalization.turn_logic import OP_INITIAL, publish_actions
from melora.personalization.turn_queue import MixProgress

ARTIST = "artist"
SYSTEM = "system"


def _seed(key: str, weight: int) -> Seed:
    return Seed(artist_key=key, name=key.upper(), weight=weight, can_expand=True)


def _similars(prefix: str, count: int = 6, match: float = 0.5) -> dict[str, float]:
    return {f"{prefix}-s{i}": match for i in range(count)}


def _tracks(count: int = 30) -> list[tuple[str, int]]:
    return [(f"t{rank}", rank) for rank in range(1, count + 1)]


def _profile(*seeds: Seed, known=(), familiarity=None) -> Profile:
    return Profile(seeds=seeds, known_tracks=frozenset(known), track_familiarity=familiarity or {})


# --- selección de semillas ---------------------------------------------------------------


def test_seeds_are_ordered_by_weight_and_capped_at_artist_mix_max():
    profile = _profile(_seed("a", 10), _seed("b", 50), _seed("c", 30), _seed("d", 40), _seed("e", 20))
    graph = {key: _similars(key) for key in "abcde"}
    chosen = select_artist_seeds(profile, graph)
    assert [seed.artist_key for seed in chosen] == ["b", "d", "c"]


def test_artist_mix_max_is_configurable_up_to_six_and_not_beyond():
    profile = _profile(*(_seed(f"k{i}", 100 - i) for i in range(9)))
    graph = {f"k{i}": _similars(f"k{i}") for i in range(9)}
    assert len(select_artist_seeds(profile, graph, artist_mix_max=5)) == 5
    assert len(select_artist_seeds(profile, graph, artist_mix_max=50)) == 6
    assert select_artist_seeds(profile, graph, artist_mix_max=0) == ()


def test_a_seed_without_graph_is_skipped_and_the_next_one_takes_its_place():
    profile = _profile(_seed("a", 90), _seed("b", 80), _seed("c", 70), _seed("d", 60))
    graph = {"a": _similars("a", count=4), "b": _similars("b"), "c": {}, "d": _similars("d", count=5)}
    chosen = select_artist_seeds(profile, graph)
    assert [seed.artist_key for seed in chosen] == ["b", "d"]


def test_ties_break_by_artist_key_and_an_artist_is_never_repeated():
    profile = _profile(_seed("z", 50), _seed("m", 50), _seed("m", 50))
    graph = {"z": _similars("z"), "m": _similars("m")}
    assert [seed.artist_key for seed in select_artist_seeds(profile, graph)] == ["m", "z"]


# --- material ----------------------------------------------------------------------------


def _material_world():
    seed = _seed("ac", 100)
    graph = {"ac": {f"sim{i}": 0.9 - i * 0.06 for i in range(9)}}
    top = {"ac": _tracks(), **{f"sim{i}": _tracks() for i in range(9)}}
    return seed, graph, top


def test_the_seed_artist_gives_at_most_ten_and_each_similar_at_most_two():
    seed, graph, top = _material_world()
    material = select_artist_mix(_profile(seed), seed, graph, top, target=40)
    per_artist: dict[str, int] = {}
    for artist_key, _ in material:
        per_artist[artist_key] = per_artist.get(artist_key, 0) + 1
    assert per_artist["ac"] == 10
    assert all(count <= 2 for key, count in per_artist.items() if key != "ac")


def test_forty_percent_of_the_first_twenty_five_is_the_seed_artist():
    seed, graph, top = _material_world()
    material = select_artist_mix(_profile(seed), seed, graph, top, target=25)
    assert len(material) == 25
    assert sum(1 for artist_key, _ in material if artist_key == "ac") == 10
    # El reparto es por ciclos de cinco: dos de la semilla y tres de similares.
    assert [artist_key == "ac" for artist_key, _ in material[:5]] == [True, True, False, False, False]


def test_known_tracks_go_first_by_familiarity_then_top_tracks_by_rank():
    seed = _seed("ac", 100)
    known = [("ac", "deep"), ("ac", "hit")]
    profile = _profile(seed, known=known, familiarity={("ac", "deep"): 3, ("ac", "hit"): 90})
    material = select_artist_mix(profile, seed, {"ac": _similars("ac")}, {"ac": _tracks()}, target=25)
    own = [track for track in material if track[0] == "ac"]
    assert own[:4] == [("ac", "hit"), ("ac", "deep"), ("ac", "t1"), ("ac", "t2")]


def test_similars_are_ordered_by_match_with_this_seed_only_and_below_the_floor_are_dropped():
    seed = _seed("ac", 100)
    graph = {"ac": {"low": 0.1, "mid": 0.4, "top": 0.8, "mid2": 0.3, "x1": 0.3, "x2": 0.3}}
    top = {key: _tracks(5) for key in ("ac", "low", "mid", "top", "mid2", "x1", "x2")}
    material = select_artist_mix(_profile(seed), seed, graph, top, target=40)
    similar_order = list(dict.fromkeys(key for key, _ in material if key != "ac"))
    assert similar_order[:2] == ["top", "mid"]
    assert "low" not in similar_order


def test_the_seed_does_not_count_as_a_similar_of_itself():
    seed = _seed("ac", 100)
    graph = {"ac": {"ac": 0.99, **_similars("ac")}}
    top = {"ac": _tracks(), **{f"ac-s{i}": _tracks() for i in range(6)}}
    material = select_artist_mix(_profile(seed), seed, graph, top, target=40)
    assert sum(1 for key, _ in material if key == "ac") == 10


# --- encaje con el planificador y el publicador ------------------------------


def _plan_world():
    seeds = (_seed("r1", 50), _seed("r2", 40), _seed("j1", 30), _seed("j2", 20))
    graph: dict[str, dict[str, float]] = {}
    for prefix, members in (("rock", ["r1", "r2"]), ("jazz", ["j1", "j2"])):
        for member in members:
            graph[member] = _similars(prefix) | {"x": 0.9}
    top = {key: [TopTrack(f"T{r}", f"t{r}", r) for r in range(1, 31)] for key in
           ("r1", "r2", "j1", "j2", "x", *(f"{p}-s{i}" for p in ("rock", "jazz") for i in range(6)))}
    return _profile(*seeds), graph, top


def _plan(**kwargs):
    profile, graph, top = _plan_world()
    return plan_batch(profile, graph, top, set(), recent_tracks={}, recent_artists=frozenset(),
                      published_tracks={}, **kwargs)


def test_plan_puts_artist_refs_after_the_classic_ones_in_weight_order():
    plan = _plan()
    assert [mix.ref for mix in plan] == [
        (DAILY, 1), (DAILY, 2), (DISCOVERY, 0), (DEEP_CUTS, 0),
        seeded_ref(ARTIST, SYSTEM, "r1"), seeded_ref(ARTIST, SYSTEM, "r2"), seeded_ref(ARTIST, SYSTEM, "j1"),
    ]


def test_an_artist_mix_is_not_planned_as_deep_cuts():
    # Deep Cuts sólo lleva los puestos 11 a 50; el Artist mix lleva el puesto 1 de la semilla.
    by_ref = {mix.ref: mix for mix in _plan()}
    artist = by_ref[seeded_ref(ARTIST, SYSTEM, "r1")]
    assert ("r1", "t1") in artist.candidates
    assert ("r1", "t1") not in by_ref[(DEEP_CUTS, 0)].candidates


def test_artist_plans_carry_title_order_and_seed_and_classic_ones_do_not():
    plan = _plan()
    classics = [mix for mix in plan if len(mix.ref) == 2]
    assert all(mix.presentation is None for mix in classics)
    artists = [mix for mix in plan if len(mix.ref) == 4]
    assert [mix.presentation for mix in artists] == [
        MixPresentation("R1 Mix", 0, "artist", "R1"),
        MixPresentation("R2 Mix", 1, "artist", "R2"),
        MixPresentation("J1 Mix", 2, "artist", "J1"),
    ]


def test_artist_mix_max_zero_plans_no_artist_mix():
    assert all(len(mix.ref) == 2 for mix in _plan(artist_mix_max=0))


def test_two_artist_mixes_share_at_most_one_track_and_other_families_at_most_five():
    plan = _plan(cross_family_max_shared=5)
    artists = [mix for mix in plan if len(mix.ref) == 4]
    for left in range(len(artists)):
        for right in range(left + 1, len(artists)):
            assert len(set(artists[left].candidates) & set(artists[right].candidates)) <= 1
    classic = {track for mix in plan if len(mix.ref) == 2 for track in mix.candidates}
    for mix in artists:
        assert len(set(mix.candidates) & classic) <= 5


def test_publish_actions_pass_the_presentation_through():
    plan = _plan()
    artist = next(mix for mix in plan if len(mix.ref) == 4)
    ids = tuple(uuid.uuid4() for _ in range(12))
    actions = publish_actions(
        [artist], {artist.ref: ids}, {artist.ref: MixProgress(False, 0, None)}, "initial",
        datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert [(a.op, a.presentation) for a in actions] == [(OP_INITIAL, artist.presentation)]
    assert artist.presentation is not None and artist.presentation.title == "R1 Mix"


# --- varios proveedores -------------------------------------------------------------------


def _two_providers(lastfm: dict[str, float], listenbrainz: dict[str, float], seed_key: str = "x") -> ProviderSimilar:
    return ProviderSimilar(
        by_provider={LISTENBRAINZ: {seed_key: listenbrainz}, LASTFM: {seed_key: lastfm}}
    )


def test_a_seed_with_three_neighbours_in_each_provider_is_eligible_by_the_union():
    profile = _profile(_seed("x", 10))
    similar = _two_providers(
        {"a1": 0.9, "a2": 0.8, "a3": 0.7}, {"b1": 0.9, "b2": 0.8, "b3": 0.7}
    )
    assert [seed.artist_key for seed in select_artist_seeds(profile, similar)] == ["x"]


def test_neighbours_shared_by_both_providers_count_once_in_the_eligibility_union():
    profile = _profile(_seed("x", 10))
    similar = _two_providers(
        {"a1": 0.9, "a2": 0.8, "a3": 0.7}, {"a1": 0.9, "a2": 0.8, "a3": 0.7}
    )
    assert select_artist_seeds(profile, similar) == ()


def test_the_mix_interleaves_providers_by_turns_and_never_by_score():
    seed = _seed("x", 10)
    # Las escalas no se comparan: todo lo de ListenBrainz puntúa más que lo de Last.fm.
    similar = _two_providers(
        {"a1": 0.6, "a2": 0.5, "a3": 0.4}, {"b1": 0.99, "b2": 0.98, "b3": 0.97}
    )
    top = {key: [("t1", 1)] for key in ("a1", "a2", "a3", "b1", "b2", "b3")}
    material = select_artist_mix(_profile(seed), seed, similar, top, target=25)
    assert [artist_key for artist_key, _ in material] == ["a1", "b1", "a2", "b2", "a3", "b3"]


def test_the_mix_applies_each_providers_own_floor():
    seed = _seed("x", 10)
    # 0,4 pasa el suelo de Last.fm (0,25) pero no el de ListenBrainz (0,5).
    similar = _two_providers({"a1": 0.4}, {"b1": 0.4, "b2": 0.6})
    top = {key: [("t1", 1)] for key in ("a1", "b1", "b2")}
    material = select_artist_mix(_profile(seed), seed, similar, top, target=25)
    assert [artist_key for artist_key, _ in material] == ["a1", "b2"]
