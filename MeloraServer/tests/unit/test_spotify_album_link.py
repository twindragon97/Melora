"""Enlace de álbum de Spotify (M20 S7, spec §1.6): lectura del embed y decisión saved/choose/not_found.

Datos SINTÉTICOS (`tests/fixtures/spotify/synthetic/embed_album.html`; la forma del embed de álbum es
supuesta, ver su README). Sin red ni base de datos.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from melora.interfaces.http.spotify_album_link import (
    MAX_CANDIDATES,
    LinkOutcome,
    decide,
    is_confident_match,
)
from melora.providers.catalog import AlbumRef
from melora.providers.playlist_import import AlbumHead, ImportErrorCode, PlaylistImportError
from melora.providers.spotify_import import SpotifyImportProvider

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "spotify" / "synthetic"
ALBUM_ID = "1A2B3C4D5E6F7G8H9I0J1K"


def provider_serving(body: str, status: int = 200) -> SpotifyImportProvider:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "open.spotify.com"
        assert request.url.path == f"/embed/album/{ALBUM_ID}"
        return httpx.Response(status, text=body)

    return SpotifyImportProvider(transport=httpx.MockTransport(handler))


def embed_with(entity: dict) -> str:
    payload = json.dumps({"props": {"pageProps": {"state": {"data": {"entity": entity}}}}})
    return f'<html><script id="__NEXT_DATA__" type="application/json">{payload}</script></html>'


async def test_lee_nombre_y_artistas_del_embed_de_album() -> None:
    provider = provider_serving((FIXTURES / "embed_album.html").read_text(encoding="utf-8"))
    head = await provider.read_album(ALBUM_ID)
    assert head == AlbumHead(source_id=ALBUM_ID, name="Synthetic Album", artists=("Artist A", "Artist B"))


async def test_authors_manda_sobre_subtitle() -> None:
    entity = {"name": "X", "type": "album", "authors": [{"name": "Real"}], "subtitle": "Otro", "trackList": []}
    head = await provider_serving(embed_with(entity)).read_album(ALBUM_ID)
    assert head.artists == ("Real",)


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ("<html>nada</html>", 200, ImportErrorCode.EMBED_SHAPE_CHANGED),
        (embed_with({"name": "X", "type": "album"}), 200, ImportErrorCode.EMBED_SHAPE_CHANGED),
        (embed_with({"type": "album", "trackList": []}), 200, ImportErrorCode.PROVIDER_CHANGED),
        (embed_with({"name": 5, "type": "album", "trackList": []}), 200, ImportErrorCode.PROVIDER_CHANGED),
        (embed_with({"name": "X", "type": "playlist", "trackList": []}), 200, ImportErrorCode.PROVIDER_CHANGED),
        ("", 404, ImportErrorCode.NOT_FOUND),
    ],
)
async def test_un_cambio_de_forma_falla_nunca_en_silencio(body: str, status: int, code: ImportErrorCode) -> None:
    with pytest.raises(PlaylistImportError) as caught:
        await provider_serving(body, status).read_album(ALBUM_ID)
    assert caught.value.code is code


async def test_id_mal_formado_no_sale_a_la_red() -> None:
    provider = SpotifyImportProvider(transport=httpx.MockTransport(lambda r: pytest.fail("sin red")))
    with pytest.raises(PlaylistImportError) as caught:
        await provider.read_album("../../etc")
    assert caught.value.code is ImportErrorCode.URL_UNSUPPORTED


# --- decisión ---------------------------------------------------------------------------

HEAD = AlbumHead(source_id=ALBUM_ID, name="Dark Side", artists=("Pink Floyd",))


def ref(browse_id: str, title: str, *artists: str) -> AlbumRef:
    return AlbumRef(browse_id=browse_id, title=title, artists=artists, year=1973)


def test_un_unico_acierto_se_guarda() -> None:
    albums = [ref("MPREb_a", "Dark Side", "Pink Floyd"), ref("MPREb_b", "Dark Side (Tribute)", "Otros")]
    result = decide(HEAD, albums)
    assert (result.outcome, result.browse_id) == (LinkOutcome.SAVED, "MPREb_a")


def test_confianza_baja_nunca_se_guarda_sola() -> None:
    # título distinto, artista distinto, y sin artista: ninguna pasa la regla.
    albums = [ref("MPREb_a", "Dark Side (Deluxe)", "Pink Floyd"), ref("MPREb_b", "Dark Side", "Otros"), ref("MPREb_c", "Dark Side")]
    result = decide(HEAD, albums)
    assert result.outcome is LinkOutcome.CHOOSE
    assert result.browse_id is None
    assert [c.browse_id for c in result.candidates] == ["MPREb_a", "MPREb_b", "MPREb_c"]


def test_dos_aciertos_es_ambiguo_y_se_ofrecen_primero() -> None:
    albums = [ref("MPREb_x", "Otro", "Otros"), ref("MPREb_a", "Dark Side", "Pink Floyd"), ref("MPREb_b", "dark side", "pink floyd")]
    result = decide(HEAD, albums)
    assert result.outcome is LinkOutcome.CHOOSE
    assert [c.browse_id for c in result.candidates] == ["MPREb_a", "MPREb_b", "MPREb_x"]


def test_sin_candidatas_es_not_found_y_tope_de_cinco() -> None:
    assert decide(HEAD, []).outcome is LinkOutcome.NOT_FOUND
    many = [ref(f"MPREb_{n}", "Otro", "Otros") for n in range(8)]
    assert len(decide(HEAD, many).candidates) == MAX_CANDIDATES


def test_las_que_no_son_album_importable_se_descartan() -> None:
    assert decide(HEAD, [ref("OLAK5uy_nope", "Dark Side", "Pink Floyd")]).outcome is LinkOutcome.NOT_FOUND


def test_origen_sin_artistas_no_puede_ser_de_confianza() -> None:
    assert not is_confident_match(AlbumHead(ALBUM_ID, "Dark Side", ()), ref("MPREb_a", "Dark Side", "Pink Floyd"))


def test_es_mas_estricta_que_pick_album_en_dos_puntos() -> None:
    """`_pick_album` acepta por título solo si el origen no trae artistas y toma la primera que
    pasa; aquí lo primero no es de confianza y lo segundo exige una única candidata."""
    no_artists = AlbumHead(ALBUM_ID, "Dark Side", ())
    one = [ref("MPREb_a", "Dark Side", "Pink Floyd")]
    assert decide(no_artists, one).outcome is LinkOutcome.CHOOSE
    two = [ref("MPREb_a", "Dark Side", "Pink Floyd"), ref("MPREb_b", "Dark Side", "Pink Floyd")]
    assert decide(HEAD, two).outcome is LinkOutcome.CHOOSE
    assert decide(HEAD, two[:1]).outcome is LinkOutcome.SAVED


@pytest.mark.parametrize(
    "only",
    [ref("MPREb_a", "Dark Side", "Otros"), ref("MPREb_a", "Dark Side (Deluxe)", "Pink Floyd"), ref("MPREb_a", "Dark Side")],
)
def test_una_unica_candidata_de_confianza_baja_se_ofrece_y_no_se_guarda(only: AlbumRef) -> None:
    result = decide(HEAD, [only])
    assert result.outcome is LinkOutcome.CHOOSE and result.browse_id is None
