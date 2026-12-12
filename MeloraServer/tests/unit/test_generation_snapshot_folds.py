from __future__ import annotations

from melora.personalization.generation_snapshot_store import (
    contributing_of,
    fold_artist_tags,
    fold_similar,
    fold_tag_tracks,
    fold_top_tracks,
    known_radio_graph,
)
from melora.personalization.graph_provider_access import ARTIST_TOP_TRACKS, SIMILAR_ARTISTS

LASTFM = "lastfm"
LB = "listenbrainz"


def _fetchable(similar: tuple[str, ...], top_tracks: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    return {SIMILAR_ARTISTS: similar, ARTIST_TOP_TRACKS: top_tracks}


def _known(artist: str, similar: bool, top_tracks: bool) -> dict[str, object]:
    return {"artist_key": artist, "similar_known": similar, "top_tracks_known": top_tracks}


class TestKnownRadioGraph:
    def test_top_tracks_not_fetchable_counts_as_known(self) -> None:
        rows = [_known("a", True, False)]
        assert known_radio_graph(rows, _fetchable((LASTFM,), ())) == frozenset({"a"})

    def test_top_tracks_fetchable_and_missing_is_not_known(self) -> None:
        rows = [_known("a", True, False)]
        assert known_radio_graph(rows, _fetchable((LASTFM,), (LB,))) == frozenset()

    def test_similar_not_fetchable_counts_as_known(self) -> None:
        rows = [_known("a", False, True)]
        assert known_radio_graph(rows, _fetchable((), (LASTFM,))) == frozenset({"a"})

    def test_similar_fetchable_and_missing_is_not_known(self) -> None:
        rows = [_known("a", False, True)]
        assert known_radio_graph(rows, _fetchable((LB,), (LASTFM,))) == frozenset()

    def test_artist_without_any_stored_answer_is_known_when_nothing_is_fetchable(self) -> None:
        rows = [_known("a", False, False)]
        assert known_radio_graph(rows, _fetchable((), ())) == frozenset({"a"})

    def test_each_artist_is_judged_on_its_own_row(self) -> None:
        rows = [_known("a", True, True), _known("b", True, False)]
        assert known_radio_graph(rows, _fetchable((LASTFM,), (LASTFM,))) == frozenset({"a"})


class TestFoldSimilar:
    def test_same_pair_in_two_providers_does_not_overwrite(self) -> None:
        rows = [
            {"provider": LB, "artist_key": "a", "similar_key": "x", "match": 0.9},
            {"provider": LASTFM, "artist_key": "a", "similar_key": "x", "match": 0.4},
        ]
        folded = fold_similar(rows)
        assert dict(folded.by_provider) == {LASTFM: {"a": {"x": 0.4}}, LB: {"a": {"x": 0.9}}}
        assert list(folded.by_provider) == [LASTFM, LB]

    def test_neighbours_are_the_union(self) -> None:
        rows = [
            {"provider": LASTFM, "artist_key": "a", "similar_key": "x", "match": 0.4},
            {"provider": LB, "artist_key": "a", "similar_key": "y", "match": 0.9},
        ]
        assert fold_similar(rows).neighbours("a") == frozenset({"x", "y"})


class TestFoldTopTracks:
    @staticmethod
    def _row(provider: str, title_key: str, rank: int) -> dict[str, object]:
        return {"provider": provider, "artist_key": "a", "title_key": title_key, "title": title_key.upper(), "rank": rank}

    def test_repeated_title_appears_once_with_the_lowest_rank(self) -> None:
        rows = [self._row(LASTFM, "s", 3), self._row(LB, "s", 1), self._row(LB, "t", 2)]
        tracks = fold_top_tracks(rows)["a"]
        assert [(t.title_key, t.rank, t.provider) for t in tracks] == [("s", 1, LB), ("t", 2, LB)]

    def test_tie_goes_to_the_fixed_order_provider_and_ranks_are_kept(self) -> None:
        rows = [self._row(LB, "s", 2), self._row(LASTFM, "s", 2), self._row(LB, "u", 7)]
        tracks = fold_top_tracks(rows)["a"]
        assert [(t.title_key, t.rank, t.provider) for t in tracks] == [("s", 2, LASTFM), ("u", 7, LB)]


class TestFoldTagTracks:
    @staticmethod
    def _row(provider: str, title_key: str, rank: int, artist_name: str) -> dict[str, object]:
        return {
            "provider": provider, "tag_key": "rock", "artist_key": "a", "title_key": title_key,
            "artist_name": artist_name, "title": f"T-{provider}", "rank": rank,
        }

    def test_names_come_from_the_first_provider_in_fixed_order(self) -> None:
        rows = [self._row(LB, "s", 1, "From LB"), self._row(LASTFM, "s", 4, "From Last")]
        tracks, names = fold_tag_tracks(rows)
        assert [(t.title_key, t.rank, t.provider) for t in tracks["rock"]] == [("s", 1, LB)]
        assert names == {("a", "s"): ("From Last", f"T-{LASTFM}")}


class TestFoldArtistTags:
    def test_provider_is_filled_and_order_kept(self) -> None:
        rows = [
            {"provider": LASTFM, "artist_key": "a", "tag_key": "rock", "tag_name": "Rock", "weight": 90},
            {"provider": LB, "artist_key": "a", "tag_key": "rock", "tag_name": "rock", "weight": 5},
        ]
        tags = fold_artist_tags(rows)["a"]
        assert [(t.tag_key, t.count, t.provider) for t in tags] == [("rock", 90, LASTFM), ("rock", 5, LB)]


def test_contributing_is_in_fixed_order_without_repeats() -> None:
    assert contributing_of([LB, LASTFM, LB]) == (LASTFM, LB)
    assert contributing_of([]) == ()
