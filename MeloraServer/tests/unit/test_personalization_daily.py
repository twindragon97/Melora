from __future__ import annotations

from melora.personalization.daily import select_daily
from melora.personalization.daily_groups import DailyGroup
from melora.personalization.profile import Profile, Seed
from melora.personalization.scoring import ProviderSimilar


def _seed(key: str, weight: int) -> Seed:
    return Seed(artist_key=key, name=key, weight=weight, can_expand=True)


def _profile(seeds: list[Seed], familiarity: dict[tuple[str, str], int]) -> Profile:
    return Profile(
        seeds=tuple(seeds), known_tracks=frozenset(familiarity), track_familiarity=familiarity
    )


def _group(*keys: str) -> DailyGroup:
    return DailyGroup(slot=1, seed_keys=keys, weight=100)


def _tops(artist: str, count: int, prefix: str = "t") -> list[tuple[str, int]]:
    return [(f"{prefix}{rank}", rank) for rank in range(1, count + 1)]


def _known(artist: str, count: int) -> dict[tuple[str, str], int]:
    return {(artist, f"k{n}"): 100 - n for n in range(count)}


def _kinds(result):
    return ["k" if title.startswith("k") else "a" for _, title in result]


def test_interleaves_three_known_to_two_adjacent():
    seeds = [_seed(f"a{n}", 10 - n) for n in range(6)]
    familiarity = {}
    for s in seeds:
        familiarity.update(_known(s.artist_key, 3))
    tops = {s.artist_key: _tops(s.artist_key, 3) for s in seeds}
    result = select_daily(_profile(seeds, familiarity), _group(*[s.artist_key for s in seeds]), {}, tops, target=10)
    assert _kinds(result) == ["k", "k", "k", "a", "a"] * 2


def test_adjacent_fills_when_known_runs_short():
    seeds = [_seed("a", 10), _seed("b", 9), _seed("c", 8), _seed("d", 7)]
    familiarity = _known("a", 1)
    tops = {s.artist_key: _tops(s.artist_key, 3) for s in seeds}
    result = select_daily(_profile(seeds, familiarity), _group("a", "b", "c", "d"), {}, tops, target=10)
    assert len(result) == 10
    assert _kinds(result).count("k") == 1


def test_known_fills_when_adjacent_runs_short():
    seeds = [_seed(f"a{n}", 10 - n) for n in range(5)]
    familiarity = {}
    for s in seeds:
        familiarity.update(_known(s.artist_key, 3))
    result = select_daily(_profile(seeds, familiarity), _group(*[s.artist_key for s in seeds]), {}, {}, target=12)
    assert len(result) == 12
    assert set(_kinds(result)) == {"k"}


def test_cap_of_three_per_artist_sums_both_parts():
    seeds = [_seed("a", 10)]
    familiarity = _known("a", 3)
    tops = {"a": _tops("a", 10)}
    result = select_daily(_profile(seeds, familiarity), _group("a"), {}, tops, target=25)
    assert len(result) == 3
    assert _kinds(result).count("k") == 3


def test_discards_when_merging_are_replaced_so_the_target_is_reached():
    """El tope de compartidas vale sobre el Daily entero; lo que descarta se repone con el siguiente."""
    seeds = [_seed("a0", 10), _seed("a1", 9), _seed("a2", 8)]
    familiarity = {
        ("a0", "k0"): 100, ("a0", "k1"): 99, ("a0", "k2"): 98,
        ("a1", "k0"): 100, ("a1", "k1"): 99,
        ("a2", "k0"): 100,
    }
    tops = {
        "a0": _tops("a0", 5),
        "a1": _tops("a1", 6),
        "a2": _tops("a2", 5),
    }
    shared = {
        ("a0", "k0"), ("a0", "k2"), ("a0", "t3"), ("a0", "t5"), ("a1", "k1"), ("a1", "t3"),
        ("a1", "t6"), ("a2", "t1"), ("a2", "t2"), ("a2", "t5"),
    }

    result = select_daily(
        _profile(seeds, familiarity), _group("a0", "a1", "a2"), {}, tops,
        target=8, shared_with_other_mixes=shared, max_shared=2,
    )

    assert len(result) == 8
    assert len(set(result)) == 8
    assert sum(1 for track in result if track in shared) <= 2


def test_adjacent_excludes_known_and_ranks_beyond_ten():
    seeds = [_seed("a", 10)]
    familiarity = {("a", "t1"): 5}
    tops = {"a": [("t1", 1), ("t2", 2), ("t11", 11), ("t3", 3)]}
    result = select_daily(_profile(seeds, familiarity), _group("a"), {}, tops, target=25)
    assert ("a", "t11") not in result
    assert result.count(("a", "t1")) == 1
    assert set(result) == {("a", "t1"), ("a", "t2"), ("a", "t3")}


def test_similar_artists_score_only_over_group_seeds():
    seeds = [_seed("g1", 10), _seed("other", 1000)]
    similar = {"g1": {"x": 0.5, "y": 0.4}, "other": {"y": 0.9}}
    tops = {"x": _tops("x", 3), "y": _tops("y", 3)}
    result = select_daily(_profile(seeds, {}), _group("g1"), similar, tops, target=2, max_shared=0)
    # x (0.5*10) va antes que y (0.4*10); con todas las semillas y ganaría por 'other'.
    assert [artist for artist, _ in result] == ["x", "y"]


def test_two_providers_interleave_adjacent_without_comparing_scores():
    seeds = [_seed("g", 10)]
    similar = ProviderSimilar(
        by_provider={
            "listenbrainz": {"g": {"p": 0.95, "q": 0.6}},
            "lastfm": {"g": {"x": 0.5, "y": 0.4}},
        }
    )
    tops = {key: _tops(key, 1) for key in ("g", "x", "y", "p", "q")}
    result = select_daily(_profile(seeds, {}), _group("g"), similar, tops, target=5)
    # Lista de Last.fm: g(10), x(5), y(4). Lista de ListenBrainz: g(10), p(9,5), q(6).
    # Por turnos: g, x, p, y, q. Ordenar por puntuación pondría p y q antes que x e y.
    assert [artist for artist, _ in result] == ["g", "x", "p", "y", "q"]


def test_each_provider_uses_its_own_match_floor_in_daily():
    seeds = [_seed("g", 10)]
    similar = ProviderSimilar(
        by_provider={"lastfm": {"g": {"x": 0.3}}, "listenbrainz": {"g": {"p": 0.3}}}
    )
    tops = {key: _tops(key, 1) for key in ("g", "x", "p")}
    result = select_daily(_profile(seeds, {}), _group("g"), similar, tops, target=5)
    # 0,3 pasa el suelo de Last.fm (0,25) y no el de ListenBrainz (0,5).
    assert [artist for artist, _ in result] == ["g", "x"]


def test_known_tracks_ordered_by_familiarity():
    seeds = [_seed("a", 10)]
    familiarity = {("a", "k_low"): 1, ("a", "k_high"): 50, ("a", "k_mid"): 10}
    result = select_daily(_profile(seeds, familiarity), _group("a"), {}, {}, target=3)
    assert result == (("a", "k_high"), ("a", "k_mid"), ("a", "k_low"))


def test_recent_tracks_go_last_in_their_queue():
    seeds = [_seed("a", 10)]
    familiarity = {("a", "k_high"): 50, ("a", "k_mid"): 10, ("a", "k_low"): 1}
    result = select_daily(
        _profile(seeds, familiarity), _group("a"), {}, {}, recent_tracks={("a", "k_high")}, target=3
    )
    assert result[-1] == ("a", "k_high")


def test_adjacent_queue_itself_excludes_known_and_far_ranks():
    # El intercalado deduplica y taparía este fallo en el resultado final, así que se mide la cola.
    from melora.personalization.daily import _adjacent_queues

    profile = _profile([_seed("a", 10)], {("a", "t1"): 5})
    tops = {"a": [("t3", 3), ("t1", 1), ("t11", 11), ("t2", 2)]}
    queues = _adjacent_queues(profile, ["a"], tops, 10)
    assert queues == {"a": [("a", "t2"), ("a", "t3")]}


def test_merge_interleaved_skips_excluded_keys() -> None:
    from melora.personalization.daily import _merge_interleaved

    known = [("a", "1"), ("a", "2")]
    adjacent = [("b", "1"), ("b", "2")]

    merged = _merge_interleaved(
        known, adjacent, known_per_cycle=1, adjacent_per_cycle=1, target=4, max_tracks_per_artist=5,
        shared_with_other_mixes=frozenset(), max_shared=1, excluded={("a", "1")},
    )

    assert merged == (("a", "2"), ("b", "1"), ("b", "2"))
