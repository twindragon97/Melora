from __future__ import annotations

from datetime import UTC, datetime, timedelta

from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY, PlannedMix
from melora.personalization.profile import Profile, Seed
from melora.personalization.tag_fill import ArtistTag
from melora.personalization.wanted_tags import TagCacheState, wanted_tags

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
VERSION = 3

SEEDS = (
    Seed("a", "A", 5, True),
    Seed("b", "B", 4, True),
    Seed("c", "C", 3, True),
)
PROFILE = Profile(seeds=SEEDS, known_tracks=frozenset(), track_familiarity={})
D1, D2 = (DAILY, 1), (DAILY, 2)
DISC, DEEP = (DISCOVERY, 1), (DEEP_CUTS, 1)
PLANNED = (
    PlannedMix(D1, (), ("a",)),
    PlannedMix(D2, (), ("b",)),
    PlannedMix(DISC, ()),
    PlannedMix(DEEP, ()),
)
ARTIST_TAGS = {
    "a": [ArtistTag("rock", 100, "Rock"), ArtistTag("indie", 50, "indie")],
    "b": [ArtistTag("jazz", 100, "Jazz"), ArtistTag("rock", 10, "rock")],
    "c": [ArtistTag("pop", 100, "Pop")],
}


def _run(needs_fill, cache=None, planned=PLANNED, artist_tags=ARTIST_TAGS):
    return wanted_tags(
        PROFILE, planned, needs_fill, artist_tags, cache or {}, now=NOW, current_version=VERSION
    )


def _keys(result):
    return [key for key, _ in result]


def test_without_needs_fill_is_empty():
    assert _run(set()) == ()


def test_daily_uses_group_seeds_only():
    assert _keys(_run({D1})) == ["rock", "indie"]


def test_discovery_uses_all_seeds():
    assert _keys(_run({DISC})) == ["rock", "jazz", "pop"]


def test_deep_cuts_never_appears():
    assert _run({DEEP}) == ()


def test_current_tags_are_not_requested():
    cache = {"rock": TagCacheState(VERSION, NOW + timedelta(days=1))}
    assert _keys(_run({D1}, cache)) == ["indie"]


def test_due_or_old_version_tags_are_requested():
    cache = {
        "rock": TagCacheState(VERSION, NOW),
        "indie": TagCacheState(VERSION - 1, NOW + timedelta(days=5)),
    }
    assert _keys(_run({D1}, cache)) == ["rock", "indie"]


def test_shared_tag_comes_out_once_in_mix_order():
    assert _keys(_run({D1, D2})) == ["rock", "indie", "jazz"]


def test_name_comes_from_highest_count():
    assert _run({D1, D2})[0] == ("rock", "Rock")


def test_name_tie_goes_to_first_artist_key():
    tags = {"b": [ArtistTag("rock", 7, "ROCK-B")], "a": [ArtistTag("rock", 7, "Rock-A")]}
    assert _run({DISC}, artist_tags=tags) == (("rock", "Rock-A"),)
