from __future__ import annotations

import pytest

from melora.personalization.discovery import (
    DISCOVERY_ARTIST_POOL,
    discovery_excluded_artists,
    discovery_pool,
    select_discovery,
)
from melora.personalization.profile import Profile, Seed


def _seed(key: str, weight: int = 10) -> Seed:
    return Seed(artist_key=key, name=key, weight=weight, can_expand=True)


def _profile(seeds: list[Seed], known: set[tuple[str, str]] = frozenset()) -> Profile:
    return Profile(
        seeds=tuple(seeds), known_tracks=frozenset(known), track_familiarity=dict.fromkeys(known, 1)
    )


def _tops(count: int) -> list[tuple[str, int]]:
    return [(f"t{rank}", rank) for rank in range(1, count + 1)]


def _excl(**overrides):
    args = dict(
        top_artist=(), recent_artist=(), loved=(), likes=(), followed=(), listen=(),
        use_listening_history=True,
    )
    args.update(overrides)
    return discovery_excluded_artists(**args)


@pytest.mark.parametrize("source", ["top_artist", "recent_artist", "loved", "likes", "followed"])
def test_each_source_excludes(source):
    assert _excl(**{source: ["x"]}) == frozenset({"x"})


def test_listen_excludes_only_with_switch_on():
    assert _excl(listen=["x"], use_listening_history=True) == frozenset({"x"})
    assert _excl(listen=["x"], use_listening_history=False) == frozenset()


def test_seeds_and_excluded_never_in_pool():
    profile = _profile([_seed("s")])
    similar = {"s": {"s": 0.9, "x": 0.9, "n": 0.5}}
    pool = discovery_pool(profile, similar, {"x"})
    assert [a.artist_key for a in pool] == ["n"]


def test_pool_cut_to_40_by_score():
    profile = _profile([_seed("s")])
    similar = {"s": {f"a{n:02d}": 1.0 - n * 0.01 for n in range(50)}}
    pool = discovery_pool(profile, similar, set())
    assert len(pool) == DISCOVERY_ARTIST_POOL == 40
    assert [a.artist_key for a in pool] == [f"a{n:02d}" for n in range(40)]


def test_match_floor_applies():
    profile = _profile([_seed("s")])
    similar = {"s": {"low": 0.1, "ok": 0.5}}
    assert [a.artist_key for a in discovery_pool(profile, similar, set())] == ["ok"]


def test_known_and_deep_rank_tracks_excluded():
    profile = _profile([_seed("s")], known={("a", "t1")})
    similar = {"s": {"a": 0.9}}
    tops = {"a": _tops(12)}
    result = select_discovery(profile, similar, tops, set(), target=10)
    titles = [title for _, title in result]
    assert "t1" not in titles
    assert "t11" not in titles and "t12" not in titles
    assert titles == ["t2", "t3"]  # tope de 2 por artista


def test_one_per_artist_while_artists_remain():
    profile = _profile([_seed("s")])
    similar = {"s": {f"a{n}": 0.9 - n * 0.01 for n in range(5)}}
    tops = {f"a{n}": _tops(5) for n in range(5)}
    result = select_discovery(profile, similar, tops, set(), target=5)
    assert [a for a, _ in result] == [f"a{n}" for n in range(5)]
    assert {t for _, t in result} == {"t1"}


def test_recent_artists_go_last():
    profile = _profile([_seed("s")])
    similar = {"s": {"a": 0.9, "b": 0.8, "c": 0.7}}
    tops = {k: _tops(2) for k in "abc"}
    result = select_discovery(profile, similar, tops, set(), recent_artists={"a"}, target=3)
    assert [a for a, _ in result] == ["b", "c", "a"]


def test_recent_tracks_go_to_end_of_queue():
    profile = _profile([_seed("s")])
    similar = {"s": {"a": 0.9}}
    result = select_discovery(
        profile, similar, {"a": _tops(3)}, set(), recent_tracks={("a", "t1")}, target=1
    )
    assert result == (("a", "t2"),)
