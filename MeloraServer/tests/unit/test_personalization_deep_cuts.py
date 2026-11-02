from __future__ import annotations

import pytest

from melora.personalization.deep_cuts import (
    DEEP_CUTS_KNOWN_PLAYS,
    DEEP_CUTS_RANK_FROM,
    DEEP_CUTS_RANK_TO,
    TopTrack,
    is_deep_cut_title,
    select_deep_cuts,
)
from melora.personalization.profile import Profile, Seed


def _seed(key: str, weight: int = 10) -> Seed:
    return Seed(artist_key=key, name=key, weight=weight, can_expand=True)


def _profile(seeds: list[Seed], familiarity: dict | None = None) -> Profile:
    familiarity = familiarity or {}
    return Profile(
        seeds=tuple(seeds), known_tracks=frozenset(familiarity), track_familiarity=familiarity
    )


def _track(rank: int, title: str | None = None) -> TopTrack:
    title = title or f"Song {rank}"
    return TopTrack(title=title, title_key=title.lower().replace(" ", ""), rank=rank)


def test_constants():
    assert (DEEP_CUTS_RANK_FROM, DEEP_CUTS_RANK_TO, DEEP_CUTS_KNOWN_PLAYS) == (11, 50, 3)


@pytest.mark.parametrize("rank, expected", [(10, False), (11, True), (50, True), (51, False)])
def test_rank_window(rank, expected):
    result = select_deep_cuts(_profile([_seed("a")]), {"a": [_track(rank)]})
    assert (len(result) == 1) is expected


@pytest.mark.parametrize("plays, expected", [(2, True), (3, False)])
def test_known_plays_threshold(plays, expected):
    track = _track(20)
    profile = _profile([_seed("a")], {("a", track.title_key): plays})
    assert (len(select_deep_cuts(profile, {"a": [track]})) == 1) is expected


def test_loved_but_unplayed_enters():
    track = _track(20)
    profile = Profile(
        seeds=(_seed("a"),),
        known_tracks=frozenset({("a", track.title_key)}),
        track_familiarity={},
    )
    assert select_deep_cuts(profile, {"a": [track]}) == (("a", track.title_key),)


@pytest.mark.parametrize(
    "title", ["Song (Live)", "Song - Remastered 2011", "Song (Acoustic)", "Song - Karaoke"]
)
def test_version_titles_out(title):
    assert not is_deep_cut_title(title)
    assert select_deep_cuts(_profile([_seed("a")]), {"a": [_track(20, title)]}) == ()


def test_normal_title_in():
    assert is_deep_cut_title("Wish You Were Here")
    assert select_deep_cuts(_profile([_seed("a")]), {"a": [_track(20, "Plain Song")]}) == (
        ("a", "plainsong"),
    )


def test_artists_by_weight():
    profile = _profile([_seed("low", 1), _seed("high", 9)])
    tops = {"low": [_track(11)], "high": [_track(11)]}
    assert [k[0] for k in select_deep_cuts(profile, tops)] == ["high", "low"]


def test_max_two_per_artist():
    tops = {"a": [_track(rank) for rank in range(11, 16)]}
    result = select_deep_cuts(_profile([_seed("a")]), tops)
    assert result == (("a", "song11"), ("a", "song12"))


def test_recent_tracks_go_last():
    tops = {"a": [_track(11), _track(12), _track(13)]}
    result = select_deep_cuts(
        _profile([_seed("a")]), tops, recent_tracks={("a", "song11")}
    )
    assert result == (("a", "song12"), ("a", "song13"))
