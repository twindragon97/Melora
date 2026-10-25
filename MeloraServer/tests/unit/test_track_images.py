"""S1b (M27): los tres traductores de pista y `SongDetails` llevan `images`."""

from __future__ import annotations

from melora.providers.catalog import ImageRef
from melora.providers.youtube_music import (
    YouTubeMusicCatalogProvider,
    _genre_track_from_row,
    _track_from_row,
)
from tests.unit.test_youtube_music_provider import _VIDEO, _FakeClient, _song_payload

SONG_URL = "https://yt3.googleusercontent.com/abc_DEF-123=w120-h120-l90-rj"
VIDEO_URL = "https://i.ytimg.com/vi/pAgnJDJN4VA/hqdefault.jpg?sqp=x&rs=y"
THUMBS = [
    {"url": SONG_URL, "width": 120, "height": 120},
    {"url": VIDEO_URL, "width": 400, "height": 225},
]
EXPECTED = (ImageRef(SONG_URL, 120, 120),)


def test_track_from_row_carries_images_and_drops_rejected_hosts() -> None:
    track = _track_from_row({"videoId": _VIDEO, "title": "t", "thumbnails": THUMBS})
    assert track is not None
    assert track.images == EXPECTED


def test_track_from_row_without_thumbnails_has_none() -> None:
    track = _track_from_row({"videoId": _VIDEO, "title": "t"})
    assert track is not None
    assert track.images == ()


def test_genre_track_carries_images_and_drops_rejected_hosts() -> None:
    row = {
        "flexColumns": [
            {
                "musicResponsiveListItemFlexColumnRenderer": {
                    "text": {
                        "runs": [
                            {
                                "text": "t",
                                "navigationEndpoint": {"watchEndpoint": {"videoId": _VIDEO}},
                            }
                        ]
                    }
                }
            }
        ],
        "thumbnail": {"musicThumbnailRenderer": {"thumbnail": {"thumbnails": THUMBS}}},
    }
    track = _genre_track_from_row(row)
    assert track is not None
    assert track.images == EXPECTED


async def test_song_details_carries_images_and_drops_rejected_hosts() -> None:
    payload = _song_payload(thumbnail={"thumbnails": THUMBS})
    result = await YouTubeMusicCatalogProvider(_FakeClient(song_result=payload)).get_song_details(
        _VIDEO
    )
    assert result.images == EXPECTED


async def test_song_details_of_another_video_carries_no_images() -> None:
    payload = _song_payload(videoId="aaaaaaaaaaa", thumbnail={"thumbnails": THUMBS})
    result = await YouTubeMusicCatalogProvider(_FakeClient(song_result=payload)).get_song_details(
        _VIDEO
    )
    assert result.images == ()
