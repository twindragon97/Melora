"""Radio sugerida."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY, plan_batch, seeded_ref
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.mix_models import MixPresentation
from melora.personalization.mix_publisher_store import RADIO_REGENERATION_INTERVAL
from melora.personalization.graph_provider_access import LASTFM, LISTENBRAINZ
from melora.personalization.profile import Profile, Seed
from melora.personalization.radio_mix import (
    radio_seed_state,
    recent_artist_plays,
    select_radio_mix,
    select_radio_seed,
)
from melora.personalization.scoring import ProviderSimilar
from melora.personalization.tag_fill import ArtistTag, TagTrack
from melora.personalization.turn_queue import MixProgress

RADIO = "radio"
SYSTEM = "system"
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


def _seed(key: str, weight: int = 10) -> Seed:
    return Seed(artist_key=key, name=key.upper(), weight=weight, can_expand=True)


def _similars(prefix: str, count: int = 6, match: float = 0.5) -> dict[str, float]:
    return {f"{prefix}-s{i}": match for i in range(count)}


def _tracks(count: int = 30) -> list[tuple[str, int]]:
    return [(f"t{rank}", rank) for rank in range(1, count + 1)]


def _profile(*seeds: Seed, known=(), familiarity=None) -> Profile:
    return Profile(seeds=seeds, known_tracks=frozenset(known), track_familiarity=familiarity or {})


# --- semilla ----------------------------------------------------------------------


def _seed_world():
    seeds = (_seed("a", 90), _seed("b", 80), _seed("c", 70))
    graph = {key: _similars(key) for key in "abc"}
    return seeds, graph


def test_the_seed_is_the_one_with_most_recent_plays_not_the_heaviest():
    seeds, graph = _seed_world()
    chosen = select_radio_seed(seeds, graph, {"a": 2, "b": 9, "c": 5})
    assert chosen is not None and chosen.artist_key == "b"


def test_ties_break_by_artist_key():
    seeds, graph = _seed_world()
    chosen = select_radio_seed(seeds, graph, {"c": 4, "b": 4})
    assert chosen is not None and chosen.artist_key == "b"


def test_an_artist_mix_seed_is_never_the_radio_seed():
    seeds, graph = _seed_world()
    chosen = select_radio_seed(seeds, graph, {"a": 99, "b": 9, "c": 5}, excluded_keys={"a"})
    assert chosen is not None and chosen.artist_key == "b"


def test_the_seed_differs_from_the_previous_generation_when_there_is_another():
    seeds, graph = _seed_world()
    chosen = select_radio_seed(seeds, graph, {"a": 9, "b": 5}, previous_key="a")
    assert chosen is not None and chosen.artist_key == "b"


def test_the_previous_seed_is_kept_when_it_is_the_only_candidate():
    seeds, graph = _seed_world()
    chosen = select_radio_seed(seeds, graph, {"a": 9}, previous_key="a")
    assert chosen is not None and chosen.artist_key == "a"


def test_a_seed_without_graph_is_skipped_and_the_next_one_takes_its_place():
    seeds, graph = _seed_world()
    graph["a"] = _similars("a", count=4)
    chosen = select_radio_seed(seeds, graph, {"a": 99, "b": 5, "c": 4})
    assert chosen is not None and chosen.artist_key == "b"


def test_without_recent_plays_there_is_no_radio():
    seeds, graph = _seed_world()
    assert select_radio_seed(seeds, graph, {}) is None


def test_the_current_radio_seed_is_held_while_it_has_not_expired():
    seeds, graph = _seed_world()
    chosen = select_radio_seed(seeds, graph, {"a": 99, "b": 1}, held_key="b")
    assert chosen is not None and chosen.artist_key == "b"


def test_a_held_seed_that_became_an_artist_seed_is_replaced():
    seeds, graph = _seed_world()
    chosen = select_radio_seed(seeds, graph, {"a": 99, "b": 1}, excluded_keys={"b"}, held_key="b")
    assert chosen is not None and chosen.artist_key == "a"


def test_with_history_off_recent_plays_come_only_from_lastfm():
    assert recent_artist_plays({"a": 3}, {"a": 8, "b": 4}, use_listening_history=False) == {"a": 3}
    assert recent_artist_plays({"a": 3}, {"a": 8, "b": 4}, use_listening_history=True) == {"a": 8, "b": 4}


def test_radio_seed_state_separates_the_current_radio_from_the_expired_one():
    progress = {
        seeded_ref(RADIO, SYSTEM, "live"): MixProgress(True, 0, NOW + timedelta(hours=3), full=True),
        seeded_ref(RADIO, SYSTEM, "old"): MixProgress(True, 0, NOW - timedelta(hours=1), full=True),
        seeded_ref("artist", SYSTEM, "x"): MixProgress(True, 0, NOW + timedelta(days=3), full=True),
        (DAILY, 1): MixProgress(True, 0, NOW + timedelta(days=1), full=True),
    }
    assert radio_seed_state(progress, NOW) == ("live", "old")


def test_a_radio_still_filling_is_current_while_it_has_not_expired():
    progress = {seeded_ref(RADIO, SYSTEM, "new"): MixProgress(True, 4, NOW + timedelta(hours=3), full=False)}
    assert radio_seed_state(progress, NOW) == ("new", None)


def test_a_radio_still_filling_but_expired_is_the_previous_one_not_the_held_one():
    # Una radio que no llega al objetivo no puede quedarse con su semilla para siempre: rota cada 24 h.
    progress = {seeded_ref(RADIO, SYSTEM, "stuck"): MixProgress(True, 14, NOW - timedelta(minutes=1), full=False)}
    assert radio_seed_state(progress, NOW) == (None, "stuck")


# --- material ----------------------------------------------------------------------------


def _material_world():
    seed = _seed("ac", 100)
    # 12 similares x 2 = 24 >= los 20 huecos de similares de 25: ninguna parte agota su cola.
    graph = {"ac": {f"sim{i}": 0.9 - i * 0.05 for i in range(12)}}
    top = {"ac": _tracks(), **{f"sim{i}": _tracks() for i in range(12)}}
    return seed, graph, top


def test_twenty_percent_of_the_first_twenty_five_is_the_seed_artist():
    seed, graph, top = _material_world()
    material = select_radio_mix(_profile(seed), seed, graph, top, target=25)
    assert len(material) == 25
    assert sum(1 for artist_key, _ in material if artist_key == "ac") == 5
    # Ciclos de cinco: una de la semilla y cuatro de similares.
    assert [artist_key == "ac" for artist_key, _ in material[:5]] == [True, False, False, False, False]


def test_the_seed_gives_at_most_ten_and_each_similar_at_most_two():
    seed, graph, top = _material_world()
    material = select_radio_mix(_profile(seed), seed, graph, top, target=60)
    per_artist: dict[str, int] = {}
    for artist_key, _ in material:
        per_artist[artist_key] = per_artist.get(artist_key, 0) + 1
    assert per_artist["ac"] == 10
    assert all(count <= 2 for key, count in per_artist.items() if key != "ac")


def test_unknown_tracks_go_first_in_the_seed_and_in_the_similars_then_the_known_ones():
    seed = _seed("ac", 100)
    graph = {"ac": {"sim": 0.9, **_similars("ac")}}
    top = {"ac": _tracks(), "sim": _tracks(), **{f"ac-s{i}": _tracks() for i in range(6)}}
    known = [("ac", "t1"), ("ac", "t2"), ("sim", "t1")]
    profile = _profile(seed, known=known, familiarity={("ac", "t1"): 9, ("ac", "t2"): 5, ("sim", "t1"): 7})
    material = select_radio_mix(profile, seed, graph, top, target=25)
    assert [track for track in material if track[0] == "ac"][:3] == [("ac", "t3"), ("ac", "t4"), ("ac", "t5")]
    assert [track for track in material if track[0] == "sim"] == [("sim", "t2"), ("sim", "t3")]


def test_known_tracks_fill_the_seed_after_the_unknown_ones_run_out():
    seed = _seed("ac", 100)
    profile = _profile(seed, known=[("ac", "t1")], familiarity={("ac", "t1"): 9})
    top = {"ac": _tracks(2)}
    material = select_radio_mix(profile, seed, {"ac": _similars("ac")}, top, target=25)
    assert material == (("ac", "t2"), ("ac", "t1"))


# --- encaje con el planificador -----------------------------------------


def _plan_world():
    seeds = (_seed("r1", 50), _seed("r2", 40), _seed("j1", 30), _seed("j2", 20))
    graph: dict[str, dict[str, float]] = {}
    for prefix, members in (("rock", ["r1", "r2"]), ("jazz", ["j1", "j2"])):
        for member in members:
            graph[member] = _similars(prefix) | {"x": 0.9}
    top = {key: [TopTrack(f"T{r}", f"t{r}", r) for r in range(1, 31)] for key in
           ("r1", "r2", "j1", "j2", "x", *(f"{p}-s{i}" for p in ("rock", "jazz") for i in range(6)))}
    return _profile(*seeds), graph, top


def _plan(plays, *, artist_tags=None, tag_tracks=None, **kwargs):
    profile, graph, top = _plan_world()
    return plan_batch(profile, graph, top, set(), recent_tracks={}, recent_artists=frozenset(),
                      published_tracks={}, radio_recent_plays=plays, artist_tags=artist_tags,
                      tag_tracks=tag_tracks, **kwargs)


def _radios(plan):
    return [mix for mix in plan if mix.ref[0] == RADIO]


def test_plan_picks_the_most_recent_artist_that_is_not_an_artist_mix_seed():
    # Artist toma r1, r2 y j1 por peso: r1 es el que más suena pero no puede ser la radio.
    plan = _plan({"r1": 99, "r2": 50, "j1": 20, "j2": 3})
    assert [mix.ref for mix in _radios(plan)] == [seeded_ref(RADIO, SYSTEM, "j2")]
    plan = _plan({"r1": 99, "r2": 50, "j1": 20, "j2": 3}, artist_mix_max=1)
    assert [mix.ref for mix in _radios(plan)] == [seeded_ref(RADIO, SYSTEM, "r2")]


def test_plan_titles_the_radio_with_the_seed_name_and_marks_the_seed_as_artist():
    (radio,) = _radios(_plan({"j2": 3}))
    assert radio.presentation == MixPresentation("J2 Radio", 0, "artist", "J2")


def test_plan_puts_the_radio_after_artist_and_genre():
    tags = {"r1": [ArtistTag("rock", 90, "Rock")], "r2": [ArtistTag("rock", 80, "Rock")]}
    tag_tracks = {"rock": [TagTrack("g", f"t{i}", i) for i in range(1, 31)]}
    kinds = [mix.ref[0] for mix in _plan({"j2": 3}, artist_tags=tags, tag_tracks=tag_tracks)]
    assert kinds == [DAILY, DAILY, DISCOVERY, DEEP_CUTS, "artist", "artist", "artist", "genre", RADIO]


def test_plan_without_recent_plays_or_with_max_zero_has_no_radio():
    assert _radios(_plan({})) == []
    assert _radios(_plan({"j2": 3}, radio_suggested_max=0)) == []


def test_plan_keeps_the_held_seed_and_avoids_the_expired_one():
    plays = {"j2": 3, "j1": 20, "r1": 99}
    assert [m.ref[3] for m in _radios(_plan(plays, artist_mix_max=1, held_radio_seed="j2"))] == ["j2"]
    assert [m.ref[3] for m in _radios(_plan(plays, artist_mix_max=1, previous_radio_seed="j1"))] == ["j2"]


def test_radio_shares_at_most_one_track_with_another_radio_and_five_with_other_families():
    plan = _plan({"j2": 3, "j1": 20}, artist_mix_max=1, radio_suggested_max=2)
    radios = _radios(plan)
    assert len(radios) == 2
    assert len(set(radios[0].candidates) & set(radios[1].candidates)) <= 1
    other = {track for mix in plan if mix.ref[0] != RADIO for track in mix.candidates}
    for mix in radios:
        assert len(set(mix.candidates) & other) <= 5


def test_radio_regenerates_every_twenty_four_hours():
    assert RADIO_REGENERATION_INTERVAL == timedelta(hours=24)


# --- varios proveedores -------------------------------------------------------------------


def _two_providers(lastfm: dict[str, float], listenbrainz: dict[str, float]) -> ProviderSimilar:
    return ProviderSimilar(by_provider={LISTENBRAINZ: {"x": listenbrainz}, LASTFM: {"x": lastfm}})


def test_the_radio_seed_is_eligible_by_the_union_of_providers():
    similar = _two_providers({"a1": 0.9, "a2": 0.8, "a3": 0.7}, {"b1": 0.9, "b2": 0.8, "b3": 0.7})
    chosen = select_radio_seed([_seed("x")], similar, {"x": 4})
    assert chosen is not None and chosen.artist_key == "x"


def test_neighbours_shared_by_both_providers_count_once_for_the_radio_seed():
    similar = _two_providers({"a1": 0.9, "a2": 0.8, "a3": 0.7}, {"a1": 0.9, "a2": 0.8, "a3": 0.7})
    assert select_radio_seed([_seed("x")], similar, {"x": 4}) is None


def test_the_radio_interleaves_providers_by_turns_and_never_by_score():
    seed = _seed("x")
    # Todo lo de ListenBrainz puntúa más que lo de Last.fm, y aun así se intercala.
    similar = _two_providers({"a1": 0.6, "a2": 0.5, "a3": 0.4}, {"b1": 0.99, "b2": 0.98, "b3": 0.97})
    top = {key: [("t1", 1)] for key in ("a1", "a2", "a3", "b1", "b2", "b3")}
    material = select_radio_mix(_profile(seed), seed, similar, top, target=25)
    assert [artist_key for artist_key, _ in material] == ["a1", "b1", "a2", "b2", "a3", "b3"]


def test_a_neighbour_in_both_providers_keeps_its_first_turn_and_is_not_summed():
    seed = _seed("x")
    # `s` está en las dos; en ListenBrainz tiene la mejor nota, pero ya salió en el turno de Last.fm.
    similar = _two_providers({"a1": 0.9, "s": 0.8}, {"s": 0.99, "b1": 0.98})
    top = {key: [("t1", 1)] for key in ("a1", "s", "b1")}
    material = select_radio_mix(_profile(seed), seed, similar, top, target=25)
    assert [artist_key for artist_key, _ in material] == ["a1", "s", "b1"]
