from __future__ import annotations

from melora.personalization.graph_provider_access import LASTFM, LISTENBRAINZ
from melora.personalization.profile import Seed
from melora.personalization.tag_fill import (
    TAG_FILL_DENYLIST,
    TAG_FILL_TAGS,
    TAG_FILL_UP_TO,
    ArtistTag,
    TagTrack,
    choose_fill_tags,
    select_tag_fill,
)


def _seed(key: str, weight: int) -> Seed:
    return Seed(artist_key=key, name=key, weight=weight, can_expand=True)


def _tt(artist: str, title: str, rank: int) -> TagTrack:
    return TagTrack(artist_key=artist, title_key=title, rank=rank)


def _select(tags, tracks, **kwargs):
    params = dict(known_tracks=frozenset(), max_tracks_per_artist=3, limit=12)
    params.update(kwargs)
    return select_tag_fill(tags, tracks, **params)


def test_constants() -> None:
    assert (TAG_FILL_TAGS, TAG_FILL_UP_TO, TAG_FILL_DENYLIST) == (3, 12, ("seen live",))


def test_choose_scores_count_times_weight() -> None:
    seeds = [_seed("a", 10), _seed("b", 1)]
    tags = {
        "a": [ArtistTag("rock", 5), ArtistTag("pop", 4), ArtistTag("jazz", 3)],
        "b": [ArtistTag("metal", 100), ArtistTag("jazz", 1)],
    }
    # rock 50, pop 40, jazz 31, metal 100 -> sin peso, metal(100) y jazz(4) pasarian delante
    assert choose_fill_tags(seeds, tags, count=3) == ("metal", "rock", "pop")
    assert choose_fill_tags(seeds, tags, count=2) == ("metal", "rock")


def test_choose_weight_decides_over_raw_count() -> None:
    seeds = [_seed("a", 10), _seed("b", 1)]
    tags = {"a": [ArtistTag("x", 2)], "b": [ArtistTag("y", 15)]}
    assert choose_fill_tags(seeds, tags, count=1) == ("x",)


def test_choose_excludes_denylist_normalized() -> None:
    seeds = [_seed("a", 1)]
    tags = {"a": [ArtistTag("seen live", 100), ArtistTag("rock", 1)]}
    assert choose_fill_tags(seeds, tags) == ("rock",)
    assert choose_fill_tags(seeds, tags, denylist=("Seen Live",)) == ("rock",)


def test_choose_ignores_tags_of_non_seeds() -> None:
    seeds = [_seed("a", 1)]
    tags = {"a": [ArtistTag("rock", 1)], "other": [ArtistTag("pop", 999)]}
    assert choose_fill_tags(seeds, tags) == ("rock",)


def test_choose_ties_by_key_and_empty() -> None:
    seeds = [_seed("a", 1)]
    tags = {"a": [ArtistTag("b", 1), ArtistTag("a", 1)]}
    assert choose_fill_tags(seeds, tags) == ("a", "b")
    assert choose_fill_tags([], tags) == ()


def test_choose_does_not_sum_counts_across_providers() -> None:
    seeds = [_seed("a", 1)]
    tags = {
        "a": [
            ArtistTag("rock", 500, "rock", LISTENBRAINZ),  # votos de MusicBrainz
            ArtistTag("pop", 100, "pop", LASTFM),  # peso de Last.fm, 0-100
        ]
    }
    # Cada proveedor aporta su primera; el orden de proveedores es el fijo, no el de la cuenta (500 > 100).
    assert choose_fill_tags(seeds, tags, count=2) == ("pop", "rock")


def test_choose_returns_a_tag_shared_by_two_providers_once() -> None:
    seeds = [_seed("a", 1)]
    tags = {
        "a": [
            ArtistTag("rock", 10, "rock", LASTFM),
            ArtistTag("pop", 4, "pop", LASTFM),
            ArtistTag("rock", 9, "rock", LISTENBRAINZ),
            ArtistTag("jazz", 3, "jazz", LISTENBRAINZ),
        ]
    }
    # Last.fm: rock, pop. MusicBrainz: rock, jazz. Turnos: rock (repetida, una vez), luego pop y jazz.
    assert choose_fill_tags(seeds, tags, count=5) == ("rock", "pop", "jazz")


def test_round_robin_between_tags_and_rank_within() -> None:
    tracks = {
        "t1": [_tt("a2", "y", 2), _tt("a1", "x", 1)],
        "t2": [_tt("b1", "p", 1), _tt("b2", "q", 2)],
    }
    assert _select(["t1", "t2"], tracks) == (
        ("a1", "x"),
        ("b1", "p"),
        ("a2", "y"),
        ("b2", "q"),
    )


def test_excluded_artists_are_dropped() -> None:
    tracks = {"t1": [_tt("known", "x", 1), _tt("new", "y", 2)]}
    assert _select(["t1"], tracks, excluded_artists={"known"}) == (("new", "y"),)
    assert _select(["t1"], tracks) == (("known", "x"), ("new", "y"))


def test_known_and_already_in_mix_are_dropped() -> None:
    tracks = {"t1": [_tt("a", "x", 1), _tt("b", "y", 2), _tt("c", "z", 3)]}
    out = _select(["t1"], tracks, known_tracks={("a", "x")}, already_in_mix={("b", "y")})
    assert out == (("c", "z"),)


def test_artist_cap_counts_what_is_already_in_mix() -> None:
    tracks = {"t1": [_tt("a", str(i), i) for i in range(5)]}
    assert len(_select(["t1"], tracks, max_tracks_per_artist=2)) == 2
    out = _select(["t1"], tracks, max_tracks_per_artist=2, already_in_mix={("a", "z")})
    assert len(out) == 1


def test_limit_and_dedup_across_tags() -> None:
    tracks = {
        "t1": [_tt("a", "x", 1), _tt("b", "y", 2)],
        "t2": [_tt("a", "x", 1), _tt("c", "z", 2)],
    }
    assert _select(["t1", "t2"], tracks, limit=2) == (("a", "x"), ("c", "z"))
    assert _select(["t1", "t2"], tracks, limit=0) == ()


def test_shared_quota() -> None:
    tracks = {"t1": [_tt("a", "x", 1), _tt("b", "y", 2), _tt("c", "z", 3)]}
    shared = {("a", "x"), ("b", "y")}
    assert _select(["t1"], tracks, shared_with_other_mixes=shared, max_shared=1) == (
        ("a", "x"),
        ("c", "z"),
    )


def test_no_tags_is_empty() -> None:
    assert _select([], {}) == ()
    assert _select(["missing"], {}) == ()
