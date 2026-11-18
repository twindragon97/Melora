"""La preselección de superviviente de la vista previa de artistas (spec m24d §5.3, D-365)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from melora.catalog.merge_preview import ArtistDetail, _suggested_artist_survivor

_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_A = UUID(int=1)
_B = UUID(int=2)


def _artist(
    artist_id: UUID,
    *,
    mbid: str | None = None,
    channel: str | None = None,
    tracks: int = 0,
    age_days: int = 0,
) -> ArtistDetail:
    return ArtistDetail(
        id=artist_id,
        name="x",
        youtube_channel_id=channel,
        mbid=mbid,
        track_count=tracks,
        album_count=0,
        created_at=_NOW - timedelta(days=age_days),
    )


def test_links_beat_more_tracks() -> None:
    linked = _artist(_A, mbid="m", tracks=1)
    unlinked = _artist(_B, tracks=50)
    assert _suggested_artist_survivor(unlinked, linked) == _A
    assert _suggested_artist_survivor(linked, unlinked) == _A


def test_either_kind_of_link_counts() -> None:
    assert _artist(_A, channel="UC1").has_links
    assert _artist(_A, mbid="m").has_links
    assert not _artist(_A).has_links


def test_same_links_state_more_tracks_wins() -> None:
    few = _artist(_A, mbid="m", tracks=2, age_days=100)
    many = _artist(_B, channel="UC", tracks=9)
    assert _suggested_artist_survivor(few, many) == _B


def test_tie_on_links_and_tracks_takes_the_oldest() -> None:
    newer = _artist(_A, tracks=3, age_days=1)
    older = _artist(_B, tracks=3, age_days=10)
    assert _suggested_artist_survivor(newer, older) == _B
    assert _suggested_artist_survivor(older, newer) == _B


def test_full_tie_is_deterministic_by_id() -> None:
    assert _suggested_artist_survivor(_artist(_B), _artist(_A)) == _A
    assert _suggested_artist_survivor(_artist(_A), _artist(_B)) == _A
