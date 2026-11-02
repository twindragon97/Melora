from melora.personalization.assembly import assemble
from melora.personalization.scoring import ScoredArtist


def _artists(*keys: str) -> list[ScoredArtist]:
    return [ScoredArtist(artist_key=key, score=10.0 - index) for index, key in enumerate(keys)]


def _queue(artist: str, *titles: str) -> list[tuple[str, str]]:
    return [(artist, title) for title in titles]


def test_turns_interleave_artists_in_score_order() -> None:
    result = assemble(
        _artists("a", "b"),
        {"a": _queue("a", "1", "2"), "b": _queue("b", "1", "2")},
        max_tracks_per_artist=3,
    )
    assert result == (("a", "1"), ("b", "1"), ("a", "2"), ("b", "2"))


def test_max_tracks_per_artist_caps() -> None:
    result = assemble(
        _artists("a", "b"),
        {"a": _queue("a", "1", "2", "3", "4"), "b": _queue("b", "1")},
        max_tracks_per_artist=2,
    )
    assert result == (("a", "1"), ("b", "1"), ("a", "2"))


def test_target_cuts() -> None:
    result = assemble(
        _artists("a", "b"),
        {"a": _queue("a", "1", "2"), "b": _queue("b", "1", "2")},
        target=3,
        max_tracks_per_artist=3,
    )
    assert result == (("a", "1"), ("b", "1"), ("a", "2"))


def test_rotation_sends_recent_tracks_to_end_of_queue() -> None:
    result = assemble(
        _artists("a"),
        {"a": _queue("a", "1", "2", "3")},
        recent_tracks={("a", "1")},
        max_tracks_per_artist=2,
    )
    assert result == (("a", "2"), ("a", "3"))


def test_rotation_still_uses_recent_track_when_nothing_else() -> None:
    result = assemble(
        _artists("a"),
        {"a": _queue("a", "1", "2")},
        recent_tracks={("a", "1")},
        max_tracks_per_artist=3,
    )
    assert result == (("a", "2"), ("a", "1"))


def test_artist_rotation_only_with_flag() -> None:
    queues = {"a": _queue("a", "1"), "b": _queue("b", "1")}
    kwargs = {"recent_artists": {"a"}, "max_tracks_per_artist": 2}
    assert assemble(_artists("a", "b"), queues, rotate_artists=False, **kwargs) == (
        ("a", "1"),
        ("b", "1"),
    )
    assert assemble(_artists("a", "b"), queues, rotate_artists=True, **kwargs) == (
        ("b", "1"),
        ("a", "1"),
    )


def test_deduplicates_within_list() -> None:
    result = assemble(
        _artists("a", "b"),
        {"a": [("a", "1"), ("a", "1"), ("a", "2")], "b": [("a", "2")]},
        max_tracks_per_artist=3,
    )
    assert result == (("a", "1"), ("a", "2"))


def test_shared_quota_of_one() -> None:
    result = assemble(
        _artists("a", "b"),
        {"a": _queue("a", "1", "2"), "b": _queue("b", "1", "2")},
        shared_with_other_mixes={("a", "1"), ("b", "1"), ("b", "2")},
        max_tracks_per_artist=2,
    )
    assert result == (("a", "1"), ("a", "2"))


def test_shared_quota_is_configurable() -> None:
    result = assemble(
        _artists("a", "b"),
        {"a": _queue("a", "1"), "b": _queue("b", "1")},
        shared_with_other_mixes={("a", "1"), ("b", "1")},
        max_shared=2,
        max_tracks_per_artist=2,
    )
    assert result == (("a", "1"), ("b", "1"))


def test_artist_without_queue_is_skipped() -> None:
    result = assemble(
        _artists("a", "b"), {"b": _queue("b", "1")}, max_tracks_per_artist=2
    )
    assert result == (("b", "1"),)


def test_everything_empty_gives_empty_list() -> None:
    assert assemble([], {}, max_tracks_per_artist=2) == ()
