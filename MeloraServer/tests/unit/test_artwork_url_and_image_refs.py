"""S1a (M27): normalizador de URL v1 y `ImageRef` en los traductores de álbum y artista."""

from __future__ import annotations

import pytest

from melora.providers.artwork_url import canonical_source_url, strip_size_suffix
from melora.providers.catalog import ImageRef
from melora.providers.youtube_music import (
    _album_ref_from_row,
    _external_artist_from_row,
    _images_from,
    _related_artist_from_row,
)

ALBUM_URL = "https://yt3.googleusercontent.com/abc_DEF-123=w544-h544-l90-rj"
ARTIST_URL = "https://lh3.googleusercontent.com/xyz_987=w60-h60-p-l90-rj"
ALBUM_BASE = "https://yt3.googleusercontent.com/abc_DEF-123"
ARTIST_BASE = "https://lh3.googleusercontent.com/xyz_987"
ARTIST_ID = "UC" + "a" * 22


def test_strips_everything_after_last_equals() -> None:
    assert strip_size_suffix(ALBUM_URL) == ALBUM_BASE
    assert strip_size_suffix(ARTIST_URL) == ARTIST_BASE


def test_two_sizes_of_the_same_image_share_a_base() -> None:
    assert strip_size_suffix(ALBUM_BASE + "=w60-h60-l90-rj") == ALBUM_BASE


def test_query_is_dropped() -> None:
    assert strip_size_suffix(ALBUM_BASE + "=w60-h60?token=secret") == ALBUM_BASE


@pytest.mark.parametrize(
    "host", ["yt3.googleusercontent.com", "lh3.googleusercontent.com", "yt3.ggpht.com"]
)
def test_allowed_hosts(host: str) -> None:
    assert strip_size_suffix(f"https://{host}/id=w1-h1") == f"https://{host}/id"


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/id=w1-h1",
        "https://yt3.googleusercontent.com.evil.example/id=w1",
        "https://i.ytimg.com/vi/x/hq.jpg",
    ],
)
def test_host_outside_list_rejected(url: str) -> None:
    assert strip_size_suffix(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/id=w1-h1",
        "https://10.0.0.5/id=w1-h1",
        "https://[::1]/id=w1-h1",
        "https://[::ffff:127.0.0.1]/id=w1-h1",
        "https://2130706433/id=w1-h1",
    ],
)
def test_ip_literal_rejected(url: str) -> None:
    assert strip_size_suffix(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://user:pw@yt3.googleusercontent.com/id=w1",
        "https://yt3.googleusercontent.com@evil.example/id=w1",
        "https://evil.example@yt3.googleusercontent.com/id=w1",
    ],
)
def test_userinfo_rejected(url: str) -> None:
    assert strip_size_suffix(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "http://yt3.googleusercontent.com/id=w1",
        "ftp://yt3.googleusercontent.com/id=w1",
        "//yt3.googleusercontent.com/id=w1",
        "yt3.googleusercontent.com/id=w1",
        "",
    ],
)
def test_non_https_rejected(url: str) -> None:
    assert strip_size_suffix(url) is None


def test_other_port_rejected_and_443_accepted() -> None:
    assert strip_size_suffix("https://yt3.googleusercontent.com:8443/id=w1") is None
    assert strip_size_suffix("https://yt3.googleusercontent.com:443/id=w1") == (
        "https://yt3.googleusercontent.com/id"
    )


def test_empty_path_rejected() -> None:
    assert strip_size_suffix("https://yt3.googleusercontent.com/") is None
    assert strip_size_suffix("https://yt3.googleusercontent.com/=w1") is None


def test_canonical_adds_kind() -> None:
    assert canonical_source_url(ALBUM_URL, "cover") == f"cover:{ALBUM_BASE}"
    assert canonical_source_url(ARTIST_URL, "artist") == f"artist:{ARTIST_BASE}"
    assert canonical_source_url("http://x/y", "cover") is None


def test_images_from_filters_and_reads_dimensions() -> None:
    raw = [
        {"url": ALBUM_URL, "width": 544, "height": 544},
        {"url": "https://127.0.0.1/a=w1", "width": 1, "height": 1},
        {"url": ALBUM_BASE + "=w60", "width": "60", "height": True},
        "no es un objeto",
        {"width": 3},
    ]
    assert _images_from(raw) == (
        ImageRef(ALBUM_URL, 544, 544),
        ImageRef(ALBUM_BASE + "=w60", None, None),
    )


@pytest.mark.parametrize("raw", [None, "x", {"url": ALBUM_URL}, 5])
def test_images_from_non_list_is_empty(raw: object) -> None:
    assert _images_from(raw) == ()


def test_album_ref_carries_images() -> None:
    ref = _album_ref_from_row(
        {
            "browseId": "MPREb_x",
            "title": "T",
            "thumbnails": [{"url": ALBUM_URL, "width": 544, "height": 544}],
        }
    )
    assert ref is not None
    assert ref.images == (ImageRef(ALBUM_URL, 544, 544),)


def test_album_ref_without_thumbnails_has_none() -> None:
    ref = _album_ref_from_row({"browseId": "MPREb_x", "title": "T"})
    assert ref is not None and ref.images == ()


def test_external_artist_carries_images() -> None:
    ref = _external_artist_from_row(
        {
            "browseId": ARTIST_ID,
            "artist": "A",
            "thumbnails": [{"url": ARTIST_URL, "width": 60, "height": 60}],
        }
    )
    assert ref is not None
    assert ref.images == (ImageRef(ARTIST_URL, 60, 60),)


def test_related_artist_carries_images_and_keeps_p_suffix_in_canonical() -> None:
    ref = _related_artist_from_row(
        {
            "browseId": ARTIST_ID,
            "title": "A",
            "thumbnails": [{"url": ARTIST_URL, "width": 60, "height": 60}],
        }
    )
    assert ref is not None
    assert ref.images[0].url.endswith("-p-l90-rj")
    assert canonical_source_url(ref.images[0].url, "artist") == f"artist:{ARTIST_BASE}"


async def test_get_artist_and_get_album_carry_images() -> None:
    from melora.providers.youtube_music import YouTubeMusicCatalogProvider
    from tests.unit.test_youtube_music_provider import _ARTIST_PAGE, _AC_DC, _FakeClient

    artist_page = {
        **_ARTIST_PAGE,
        "thumbnails": [{"url": ARTIST_URL, "width": 60, "height": 60}],
    }
    page = await YouTubeMusicCatalogProvider(_FakeClient(artist_result=artist_page)).get_artist(
        _AC_DC
    )
    assert page.images == (ImageRef(ARTIST_URL, 60, 60),)

    album = {
        "title": "x",
        "tracks": [],
        "thumbnails": [{"url": ALBUM_URL, "width": 544, "height": 544}],
    }
    detail = await YouTubeMusicCatalogProvider(_FakeClient(album_result=album)).get_album(
        "MPREb_ayypnd2M0Yv"
    )
    assert detail is not None
    assert detail.images == (ImageRef(ALBUM_URL, 544, 544),)
