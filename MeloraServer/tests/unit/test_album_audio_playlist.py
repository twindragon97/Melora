"""`audioPlaylistId` del álbum y sus grabaciones de audio (ADR-0021 §1). Sin red."""

from __future__ import annotations

from typing import Any

import pytest

from melora.providers.catalog import ArtistRef
from melora.providers.errors import UpstreamChanged
from melora.providers.youtube_music import YouTubeMusicCatalogProvider

pytestmark = pytest.mark.asyncio

_BROWSE_ID = "MPREb_abcdEFGH123"
_PLAYLIST_ID = "OLAK5uy_lJ-FMxRxV5G3qhTT1Rw4-pKqcPvUXWj_Y"
_ALBUM_ARTISTS = (ArtistRef(name="The Police", provider_id="UCbsRGw640UF_F7AIwHW-zmg"),)


class _FakeClient:
    def __init__(self, album: Any = None, playlist: Any = None) -> None:
        self._album = album
        self._playlist = playlist
        self.album_calls: list[str] = []
        self.playlist_calls: list[tuple[str, Any]] = []

    def get_album(self, browse_id: str) -> Any:
        self.album_calls.append(browse_id)
        return self._album

    def get_playlist(self, playlist_id: str, limit: Any = 100) -> Any:
        self.playlist_calls.append((playlist_id, limit))
        return self._playlist


def _album(**extra: Any) -> dict[str, Any]:
    return {"title": "Synchronicity", "year": "1983", "artists": [], "tracks": [], **extra}


def _atv_rows(count: int) -> list[dict[str, Any]]:
    return [
        {
            "videoId": f"vid{index:08d}"[:11].ljust(11, "x"),
            "title": f"Pista {index}",
            "artists": [],
            "album": {"name": "Synchronicity"},
            "duration_seconds": 200 + index,
            "videoType": "MUSIC_VIDEO_TYPE_ATV",
        }
        for index in range(count)
    ]


async def _album_detail(raw: Any):
    provider = YouTubeMusicCatalogProvider(_FakeClient(album=raw))
    try:
        return await provider.get_album(_BROWSE_ID)
    finally:
        await provider.aclose()


async def test_audio_playlist_id_valido_se_lee() -> None:
    detail = await _album_detail(_album(audioPlaylistId=_PLAYLIST_ID))

    assert detail is not None
    assert detail.audio_playlist_id == _PLAYLIST_ID


@pytest.mark.parametrize(
    "value",
    [
        "PLxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
        "OLAK5uy_corto",
        "OLAK5uy_" + "a" * 65,
        _PLAYLIST_ID + "\n",
        "OLAK5uy_" + "ñ" * 30,
        "OLAK5uy_" + "a" * 20 + "&list=x",
        42,
        None,
    ],
)
async def test_audio_playlist_id_malformado_es_none_y_la_pagina_sale(value: Any) -> None:
    detail = await _album_detail(_album(audioPlaylistId=value))

    assert detail is not None
    assert detail.audio_playlist_id is None
    assert detail.title == "Synchronicity"


async def test_audio_playlist_id_ausente_es_none() -> None:
    detail = await _album_detail(_album())

    assert detail is not None and detail.audio_playlist_id is None


async def test_audio_tracks_doce_filas_atv_en_orden_y_heredan_artistas() -> None:
    client = _FakeClient(playlist={"tracks": _atv_rows(12)})
    provider = YouTubeMusicCatalogProvider(client)
    try:
        tracks = await provider.get_album_audio_tracks(
            _PLAYLIST_ID, expected_count=12, fallback_artists=_ALBUM_ARTISTS
        )
    finally:
        await provider.aclose()

    assert [t.title for t in tracks] == [f"Pista {i}" for i in range(12)]
    assert {t.video_type for t in tracks} == {"MUSIC_VIDEO_TYPE_ATV"}
    assert all(t.artists == _ALBUM_ARTISTS for t in tracks)
    assert tracks[3].duration_s == 203
    assert len({t.video_id for t in tracks}) == 12


async def test_audio_tracks_pide_esperado_mas_cinco_nunca_sin_tope() -> None:
    client = _FakeClient(playlist={"tracks": _atv_rows(1)})
    provider = YouTubeMusicCatalogProvider(client)
    try:
        await provider.get_album_audio_tracks(
            _PLAYLIST_ID, expected_count=12, fallback_artists=()
        )
    finally:
        await provider.aclose()

    assert client.playlist_calls == [(_PLAYLIST_ID, 17)]


@pytest.mark.parametrize(
    "playlist_id", ["PL" + "a" * 30, "OLAK5uy_corto", "", _PLAYLIST_ID + "\n", None]
)
async def test_audio_tracks_id_malformado_falla_sin_llamar_al_cliente(
    playlist_id: Any,
) -> None:
    client = _FakeClient(playlist={"tracks": _atv_rows(1)})
    provider = YouTubeMusicCatalogProvider(client)
    try:
        with pytest.raises(UpstreamChanged):
            await provider.get_album_audio_tracks(
                playlist_id, expected_count=12, fallback_artists=()
            )
    finally:
        await provider.aclose()

    assert client.playlist_calls == []


async def test_audio_tracks_forma_rota_es_upstream_changed() -> None:
    provider = YouTubeMusicCatalogProvider(_FakeClient(playlist=["no", "es", "objeto"]))
    try:
        with pytest.raises(UpstreamChanged):
            await provider.get_album_audio_tracks(
                _PLAYLIST_ID, expected_count=3, fallback_artists=()
            )
    finally:
        await provider.aclose()
