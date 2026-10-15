"""El lector de la página de género (M7 S9, D-151). Sin red.

La fixture `fixtures/genre_rock_es.json` sale de una respuesta real (Rock,
`YTMusic(language="es", location="ES")`, 2026-10-15), recortada a tres canciones
y a un elemento por estante y sin los menús ni las miniaturas.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from melora.providers.catalog import GenreKey
from melora.providers.errors import UpstreamChanged
from melora.providers.youtube_music import YouTubeMusicCatalogProvider

pytestmark = pytest.mark.asyncio

_FIXTURE = Path(__file__).parent / "fixtures" / "genre_rock_es.json"


def _page() -> dict[str, Any]:
    return json.loads(_FIXTURE.read_text(encoding="utf-8"))


def _shelves(page: dict[str, Any]) -> list[dict[str, Any]]:
    return page["contents"]["singleColumnBrowseResultsRenderer"]["tabs"][0]["tabRenderer"][
        "content"
    ]["sectionListRenderer"]["contents"]


def _song_shelf(page: dict[str, Any]) -> dict[str, Any]:
    return next(
        s["musicCarouselShelfRenderer"]
        for s in _shelves(page)
        if "musicResponsiveListItemRenderer" in s["musicCarouselShelfRenderer"]["contents"][0]
    )


class _FakeClient:
    def __init__(self, response: Any) -> None:
        self._response = response
        self.requests: list[tuple[str, dict[str, Any]]] = []

    def _send_request(self, endpoint: str, body: dict[str, Any]) -> Any:
        self.requests.append((endpoint, body))
        return self._response


async def _read(response: Any, genre: GenreKey = GenreKey.ROCK):
    client = _FakeClient(response)
    provider = YouTubeMusicCatalogProvider(client)
    try:
        return await provider.get_genre_tracks(genre), client
    finally:
        await provider.aclose()


async def test_extrae_solo_las_canciones_y_no_las_listas_ni_los_videos() -> None:
    tracks, client = await _read(_page())

    assert [t.video_id for t in tracks] == ["-SaUrDhp034", *[t.video_id for t in tracks[1:]]]
    assert len(tracks) == 3
    first = tracks[0]
    assert first.title == "Every Breath You Take"
    assert [a.name for a in first.artists] == ["The Police"]
    assert first.artists[0].provider_id == "UCbsRGw640UF_F7AIwHW-zmg"
    assert first.album_title == "Synchronicity (Remastered 2003)"
    assert {t.video_type for t in tracks} == {"MUSIC_VIDEO_TYPE_ATV"}
    assert first.duration_s is None and first.available is None
    # El vídeo musical de la fixture (OMV) no entra.
    assert all(t.video_type != "MUSIC_VIDEO_TYPE_OMV" for t in tracks)


async def test_pide_la_pagina_del_genero_por_su_params_estable() -> None:
    _, client = await _read(_page(), GenreKey.METAL)

    assert client.requests == [
        (
            "browse",
            {
                "browseId": "FEmusic_moods_and_genres_category",
                "params": "ggMPOg1uXzdlSXhKZ0hMV1Z4",
            },
        )
    ]


async def test_la_cabecera_renombrada_sigue_funcionando() -> None:
    page = _page()
    for index, section in enumerate(_shelves(page)):
        header = section["musicCarouselShelfRenderer"]["header"][
            "musicCarouselShelfBasicHeaderRenderer"
        ]
        header["title"]["runs"][0]["text"] = f"Titel-{index}"
        header["accessibilityData"]["accessibilityData"]["label"] = f"Titel-{index}"

    tracks, _ = await _read(page)

    assert len(tracks) == 3


async def test_una_pagina_solo_de_listas_y_videos_es_upstream_changed() -> None:
    page = _page()
    shelves = _shelves(page)
    shelves[:] = [s for s in shelves if s["musicCarouselShelfRenderer"] is not _song_shelf(page)]

    with pytest.raises(UpstreamChanged):
        await _read(page)


@pytest.mark.parametrize("response", [None, {}, [], "x", {"contents": {"foo": 1}}])
async def test_forma_desconocida_es_upstream_changed(response: Any) -> None:
    with pytest.raises(UpstreamChanged):
        await _read(response)


async def test_filas_ilegibles_en_el_estante_de_canciones_es_upstream_changed() -> None:
    page = _page()
    for item in _song_shelf(page)["contents"]:
        item["musicResponsiveListItemRenderer"]["flexColumns"] = []

    with pytest.raises(UpstreamChanged):
        await _read(page)


async def test_tope_de_filas() -> None:
    page = _page()
    shelf = _song_shelf(page)
    template = shelf["contents"][0]
    rows = []
    for number in range(250):
        row = copy.deepcopy(template)
        run = row["musicResponsiveListItemRenderer"]["flexColumns"][0][
            "musicResponsiveListItemFlexColumnRenderer"
        ]["text"]["runs"][0]
        run["navigationEndpoint"]["watchEndpoint"]["videoId"] = f"id{number:09d}"
        rows.append(row)
    shelf["contents"] = rows

    tracks, _ = await _read(page)

    assert len(tracks) == 100


async def test_tope_de_texto() -> None:
    page = _page()
    run = _song_shelf(page)["contents"][0]["musicResponsiveListItemRenderer"]["flexColumns"][0][
        "musicResponsiveListItemFlexColumnRenderer"
    ]["text"]["runs"][0]
    run["text"] = "A" * 5000

    tracks, _ = await _read(page)

    assert len(tracks[0].title) == 500


async def test_video_id_con_salto_de_linea_final_se_descarta() -> None:
    page = _page()
    contents = _song_shelf(page)["contents"]
    run = contents[0]["musicResponsiveListItemRenderer"]["flexColumns"][0][
        "musicResponsiveListItemFlexColumnRenderer"
    ]["text"]["runs"][0]
    run["navigationEndpoint"]["watchEndpoint"]["videoId"] = "-SaUrDhp034\n"

    tracks, _ = await _read(page)

    assert len(tracks) == 2
    assert all("\n" not in t.video_id for t in tracks)
