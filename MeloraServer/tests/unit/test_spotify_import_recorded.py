"""Proveedor de importación de Spotify contra las GRABACIONES REALES de F0 (M20). Sin red.

Los ficheros de `tests/fixtures/spotify/` son el `__NEXT_DATA__` del embed y la respuesta JSON de
`pathfinder`, ya saneados (sin token). El doble de transporte envuelve el embed en un HTML mínimo y
reinyecta un token falso en `props.pageProps.state.settings.session` al servirlo, sin tocar los ficheros.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from melora.providers.playlist_import import (
    Completeness,
    ImportErrorCode,
    PlaylistImportError,
    RetrievalPath,
)
from melora.providers.spotify_import import SpotifyImportProvider

RECORDED = Path(__file__).resolve().parents[1] / "fixtures" / "spotify"
PLAYLIST_50 = "37i9dQZF1DXcBWIGoYBM5M"
PLAYLIST_150 = "37i9dQZF1DX4UtSsGT1Sbe"
ALBUM = "6mUdeDZCsExyJLMdAfDuwh"
TRACK = "08mG3Y1vljYA6bvDt4Wqkj"
FAKE_TOKEN = "RECORDED-TEST-TOKEN-NOT-REAL"
FAR_FUTURE_MS = 4_102_444_800_000


def load(name: str) -> dict[str, Any]:
    return json.loads((RECORDED / name).read_text(encoding="utf-8"))


def embed_html(name: str) -> str:
    payload = load(name)
    state = payload["props"]["pageProps"]["state"]
    state.setdefault("settings", {})["session"] = {
        "accessToken": FAKE_TOKEN,
        "accessTokenExpirationTimestampMs": FAR_FUTURE_MS,
    }
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script></html>'


class Recorded:
    """Sirve el embed y las páginas grabadas por `offset`. `pages` vacío = pathfinder no responde."""

    def __init__(self, embed_file: str, pages: dict[int, dict[str, Any]] | None = None) -> None:
        self.embed_file = embed_file
        self.pages = pages
        self.page_offsets: list[int] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "open.spotify.com":
            return httpx.Response(200, text=embed_html(self.embed_file))
        assert request.url.host == "api-partner.spotify.com"
        offset = json.loads(request.url.params["variables"])["offset"]
        self.page_offsets.append(offset)
        if self.pages is None:
            return httpx.Response(200, json={"errors": [{"message": "PersistedQueryNotFound"}]})
        return httpx.Response(200, json=self.pages[offset])

    def provider(self) -> SpotifyImportProvider:
        return SpotifyImportProvider(transport=httpx.MockTransport(self), clock=lambda: 1_000.0)


def playlist_50() -> Recorded:
    return Recorded(f"playlist-{PLAYLIST_50}-embed.json", {0: load(f"playlist-{PLAYLIST_50}-page-0.json")})


def playlist_150(*, pathfinder: bool = True) -> Recorded:
    pages = {0: load(f"playlist-{PLAYLIST_150}-page-0.json"), 100: load(f"playlist-{PLAYLIST_150}-page-1.json")}
    return Recorded(f"playlist-{PLAYLIST_150}-embed.json", pages if pathfinder else None)


async def test_playlist_de_50_se_lee_entera_por_pathfinder() -> None:
    recorded = playlist_50()
    result = await recorded.provider().read_playlist(PLAYLIST_50)
    assert result.completeness is Completeness.COMPLETE
    assert result.retrieval_path is RetrievalPath.GRAPHQL
    assert result.declared_total == 50
    assert len(result.tracks) == 50
    assert [t.position for t in result.tracks] == list(range(50))
    for track in result.tracks:
        assert track.title
        assert track.artists
        assert all(track.artists)
        assert track.album
        assert track.duration_ms and track.duration_ms > 0
    assert result.skipped_local == 0
    assert result.skipped_episode == 0


async def test_cabecera_de_la_playlist_de_50() -> None:
    head = await playlist_50().provider().read_playlist_head(PLAYLIST_50)
    assert head.name
    assert head.declared_total == 50
    assert head.sample


async def test_playlist_de_150_se_lee_en_dos_paginas_y_en_orden() -> None:
    recorded = playlist_150()
    result = await recorded.provider().read_playlist(PLAYLIST_150)
    assert recorded.page_offsets == [0, 100]
    assert result.retrieval_path is RetrievalPath.GRAPHQL
    assert result.declared_total == 150
    assert len(result.tracks) == 150
    assert [t.position for t in result.tracks] == list(range(150))
    expected = [
        item["itemV2"]["data"]["uri"]
        for page in ("page-0", "page-1")
        for item in load(f"playlist-{PLAYLIST_150}-{page}.json")["data"]["playlistV2"]["content"]["items"]
    ]
    assert [t.source_uri for t in result.tracks] == expected


async def test_playlist_de_150_con_pathfinder_caido_es_incompleta_no_a_medias() -> None:
    recorded = playlist_150(pathfinder=False)
    with pytest.raises(PlaylistImportError) as info:
        await recorded.provider().read_playlist(PLAYLIST_150)
    assert info.value.code is ImportErrorCode.INCOMPLETE_RESULT
    assert isinstance(info.value.__cause__, PlaylistImportError)
    assert info.value.__cause__.code is ImportErrorCode.PERSISTED_QUERY_NOT_FOUND


async def test_album_grabado() -> None:
    recorded = Recorded(f"album-{ALBUM}-embed.json")
    head = await recorded.provider().read_album(ALBUM)
    assert head.name == "Back In Black"  # capitalización tal como la sirve Spotify
    assert head.artists == ("AC/DC",)


async def test_cancion_grabada() -> None:
    recorded = Recorded(f"track-{TRACK}-embed.json")
    track = await recorded.provider().read_track(TRACK)
    assert track.title.lower() == "back in black"
    assert track.artists == ("AC/DC",)
    assert track.duration_ms and track.duration_ms > 0
    assert track.source_track_id == TRACK


async def test_las_grabaciones_no_traen_locales_ni_episodios() -> None:
    # Medido: ninguna playlist grabada los tenía. Siguen SIN medir en real (research §7).
    for recorded, source_id in ((playlist_50(), PLAYLIST_50), (playlist_150(), PLAYLIST_150)):
        result = await recorded.provider().read_playlist(source_id)
        assert result.skipped_local == 0
        assert result.skipped_episode == 0
        assert len(result.tracks) == result.declared_total


async def test_tipo_desconocido_en_una_pagina_real_es_provider_changed() -> None:
    recorded = playlist_50()
    page = copy.deepcopy(recorded.pages[0])  # type: ignore[index]
    data = page["data"]["playlistV2"]["content"]["items"][0]["itemV2"]["data"]
    # La clasificación va por `uri` antes que por `__typename`: un tipo nuevo trae un uri nuevo.
    data["__typename"] = "SomethingNew"
    data["uri"] = "spotify:audiobook:" + data["uri"].rsplit(":", 1)[1]
    recorded.pages = {0: page}
    with pytest.raises(PlaylistImportError) as info:
        await recorded.provider().read_playlist(PLAYLIST_50)
    assert info.value.code is ImportErrorCode.PROVIDER_CHANGED
