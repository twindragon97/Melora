"""`ExternalSearchService.fetch_album` con la versión de audio (ADR-0021 §1, pieza 4)."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest

from melora.interfaces.http.external_search import (
    ExternalSearchService,
    ExternalSearchSettings,
    ExternalStatus,
)
from melora.providers.catalog import (
    OFFICIAL_AUDIO_VIDEO_TYPE,
    AlbumDetail,
    ArtistRef,
    CandidateTrack,
)
from melora.providers.errors import ProviderError, RateLimited, UpstreamChanged, UpstreamUnavailable

_OMV = "MUSIC_VIDEO_TYPE_OMV"
_USER = uuid.uuid4()
_ARTISTS = (ArtistRef("AC/DC"),)


class _Provider:
    def __init__(self, album: AlbumDetail, audio: tuple[CandidateTrack, ...]) -> None:
        self.album = album
        self.audio = audio
        self.audio_error: Exception | None = None
        self.album_calls = 0
        self.audio_calls: list[tuple[str, int, tuple[ArtistRef, ...]]] = []

    async def get_album(self, browse_id: str) -> AlbumDetail:
        self.album_calls += 1
        return self.album

    async def get_album_audio_tracks(
        self, playlist_id: str, *, expected_count: int, fallback_artists: tuple[ArtistRef, ...]
    ) -> tuple[CandidateTrack, ...]:
        self.audio_calls.append((playlist_id, expected_count, fallback_artists))
        if self.audio_error is not None:
            raise self.audio_error
        return self.audio


def _album(video_type: str, playlist_id: str | None) -> AlbumDetail:
    return AlbumDetail(
        browse_id="MPREb_abc",
        title="The Razors Edge",
        artists=_ARTISTS,
        tracks=(
            CandidateTrack("clipvideo01", "Thunderstruck", video_type=video_type),
            CandidateTrack("other000001", "Fire Your Guns", video_type=OFFICIAL_AUDIO_VIDEO_TYPE),
        ),
        audio_playlist_id=playlist_id,
    )


_AUDIO = (
    CandidateTrack("lhg9bYNLvOg", "Thunderstruck", video_type=OFFICIAL_AUDIO_VIDEO_TYPE),
    CandidateTrack("other000001", "Fire Your Guns", video_type=OFFICIAL_AUDIO_VIDEO_TYPE),
)


def _service(provider: _Provider, limit: int = 60) -> ExternalSearchService:
    return ExternalSearchService(
        provider,  # type: ignore[arg-type]
        ExternalSearchSettings(rate_limit_per_minute=limit),
    )


async def test_without_music_video_makes_one_provider_call() -> None:
    provider = _Provider(_album(OFFICIAL_AUDIO_VIDEO_TYPE, "OLAK5uy_x"), _AUDIO)
    fetched = await _service(provider).fetch_album(user_id=_USER, browse_id="MPREb_abc")
    assert fetched.status is ExternalStatus.OK
    assert provider.album_calls == 1
    assert provider.audio_calls == []


async def test_with_music_video_and_playlist_substitutes_audio() -> None:
    provider = _Provider(_album(_OMV, "OLAK5uy_x"), _AUDIO)
    fetched = await _service(provider).fetch_album(user_id=_USER, browse_id="MPREb_abc")
    assert fetched.status is ExternalStatus.OK
    assert fetched.album is not None
    assert fetched.album.tracks[0].video_id == "lhg9bYNLvOg"
    assert provider.album_calls == 1
    assert provider.audio_calls == [("OLAK5uy_x", 2, _ARTISTS)]


async def test_with_music_video_without_playlist_makes_one_call() -> None:
    provider = _Provider(_album(_OMV, None), _AUDIO)
    fetched = await _service(provider).fetch_album(user_id=_USER, browse_id="MPREb_abc")
    assert fetched.album is not None
    assert fetched.album.tracks[0].video_id == "clipvideo01"
    assert provider.audio_calls == []


@pytest.mark.parametrize("error", [UpstreamUnavailable("x"), RateLimited("x")])
async def test_failed_audio_call_keeps_original_rows_and_ok(error: Exception) -> None:
    provider = _Provider(_album(_OMV, "OLAK5uy_x"), _AUDIO)
    provider.audio_error = error
    fetched = await _service(provider).fetch_album(user_id=_USER, browse_id="MPREb_abc")
    assert fetched.status is ExternalStatus.OK
    assert fetched.album == replace(provider.album)
    assert len(provider.audio_calls) == 1


async def test_audio_call_consumes_no_extra_limiter_hit() -> None:
    provider = _Provider(_album(_OMV, "OLAK5uy_x"), _AUDIO)
    service = _service(provider, limit=2)
    first = await service.fetch_album(user_id=_USER, browse_id="MPREb_abc")
    second = await service.fetch_album(user_id=_USER, browse_id="MPREb_abc")
    third = await service.fetch_album(user_id=_USER, browse_id="MPREb_abc")
    assert first.status is ExternalStatus.OK
    assert second.status is ExternalStatus.OK
    assert third.status is ExternalStatus.RATE_LIMITED


class _NotFoundProvider(_Provider):
    async def get_album(self, browse_id: str) -> AlbumDetail | None:  # type: ignore[override]
        return None


class _FailingAlbumProvider(_Provider):
    error: Exception = UpstreamUnavailable("x")

    async def get_album(self, browse_id: str) -> AlbumDetail:
        raise self.error


async def test_provider_none_is_not_found() -> None:
    provider = _NotFoundProvider(_album(_OMV, None), _AUDIO)
    fetched = await _service(provider).fetch_album(user_id=_USER, browse_id="MPREb_abc")
    assert fetched.status is ExternalStatus.NOT_FOUND
    assert fetched.album is None


@pytest.mark.parametrize("error", [UpstreamUnavailable("x"), UpstreamChanged("x")])
async def test_provider_error_is_unavailable_never_not_found(error: ProviderError) -> None:
    provider = _FailingAlbumProvider(_album(_OMV, None), _AUDIO)
    provider.error = error
    fetched = await _service(provider).fetch_album(user_id=_USER, browse_id="MPREb_abc")
    assert fetched.status is ExternalStatus.UNAVAILABLE
    assert fetched.album is None


async def test_failed_audio_call_marks_versions_unresolved() -> None:
    provider = _Provider(_album(_OMV, "OLAK5uy_x"), _AUDIO)
    provider.audio_error = UpstreamUnavailable("x")
    fetched = await _service(provider).fetch_album(user_id=_USER, browse_id="MPREb_abc")
    assert fetched.audio_versions_resolved is False
    assert fetched.album == provider.album


async def test_versions_resolved_when_substituted_or_not_needed() -> None:
    substituted = await _service(_Provider(_album(_OMV, "OLAK5uy_x"), _AUDIO)).fetch_album(
        user_id=_USER, browse_id="MPREb_abc"
    )
    no_video = await _service(_Provider(_album(OFFICIAL_AUDIO_VIDEO_TYPE, "OLAK5uy_x"), _AUDIO)).fetch_album(
        user_id=_USER, browse_id="MPREb_abc"
    )
    no_playlist = await _service(_Provider(_album(_OMV, None), _AUDIO)).fetch_album(
        user_id=_USER, browse_id="MPREb_abc"
    )
    assert substituted.audio_versions_resolved is True
    assert no_video.audio_versions_resolved is True
    assert no_playlist.audio_versions_resolved is True
