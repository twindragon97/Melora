"""Proveedor de importación de Spotify (M20 S3): U-P1..U-P5. Sin red: `httpx.MockTransport`.

Los datos son SINTÉTICOS (`tests/fixtures/spotify/synthetic/`, ver su README): la forma medida
el 2026-10-28 y la supuesta se distinguen allí. Las grabaciones reales (F0) se probarán aparte.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from melora.providers.playlist_import import (
    Completeness,
    ImportErrorCode,
    PlaylistImportError,
    RetrievalPath,
)
from melora.providers.spotify_import import (
    FETCH_PLAYLIST_HASH,
    SpotifyImportProvider,
    SpotifyKind,
    is_personalized_mix,
    parse_spotify_url,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "spotify" / "synthetic"
PLAYLIST_ID = "37i9dQZF1DX4UtSsGT1Sbe"
FAR_FUTURE_MS = 4_102_444_800_000
TOKEN = "SYNTHETIC-TOKEN-NOT-REAL"
ALLOWED_HOSTS = {"open.spotify.com", "api-partner.spotify.com"}


def track_id(number: int) -> str:
    return f"{number:022d}"


def embed_html(
    *,
    rows: list[dict] | None = None,
    token: str | None = TOKEN,
    expires_ms: int | None = FAR_FUTURE_MS,
    name: str = "Synthetic Mix",
    script: bool = True,
) -> str:
    session: dict = {"isAnonymous": True}
    if token is not None:
        session["accessToken"] = token
    if expires_ms is not None:
        session["accessTokenExpirationTimestampMs"] = expires_ms
    entity = {"name": name, "type": "playlist", "trackList": rows or []}
    state = {"data": {"entity": entity}, "settings": {"session": session}}
    payload = json.dumps({"props": {"pageProps": {"state": state}}})
    if not script:
        return "<html><body>nothing here</body></html>"
    return f'<html><script id="__NEXT_DATA__" type="application/json">{payload}</script></html>'


def embed_row(number: int) -> dict:
    return {
        "uri": f"spotify:track:{track_id(number)}",
        "title": f"Song {number}",
        "subtitle": "Artist A, Artist B",
        "duration": 200_000,
        "isExplicit": False,
    }


def gql_track(number: int) -> dict:
    return {
        "uid": f"u{number}",
        "itemV2": {
            "data": {
                "__typename": "Track",
                "uri": f"spotify:track:{track_id(number)}",
                "name": f"Song {number}",
                "artists": {"items": [{"profile": {"name": "Artist A"}}]},
                "albumOfTrack": {"name": "Album"},
                "trackDuration": {"totalMilliseconds": 200_000 + number},
            }
        },
    }


def gql_data_item(data: dict) -> dict:
    return {"uid": "x", "itemV2": {"data": data}}


def gql_playlist(items: list[dict], total: int, **header: object) -> dict:
    playlist = {
        "name": "Synthetic Mix",
        "description": "desc",
        "ownerV2": {"data": {"name": "Owner"}},
        "revisionId": "rev-1",
        "content": {"totalCount": total, "items": items},
    }
    playlist.update(header)
    return {"data": {"playlistV2": playlist}}


PERSISTED_QUERY_MISSING = httpx.Response(200, json={"errors": [{"message": "PersistedQueryNotFound"}]})


class FakeSpotify:
    """Atiende embed y consulta; guarda lo que se pidió. Cada test cambia `embed` y `page`."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.embed: Callable[[], httpx.Response] = lambda: httpx.Response(200, text=embed_html())
        self.page: Callable[[int, httpx.Request], httpx.Response] = lambda offset, request: httpx.Response(
            200, json=gql_playlist([], 0)
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.url.host in ALLOWED_HOSTS, f"peticion a un host no permitido: {request.url.host}"
        if request.url.host == "open.spotify.com":
            return self.embed()
        variables = json.loads(request.url.params["variables"])
        return self.page(variables["offset"], request)

    @property
    def page_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == "api-partner.spotify.com"]

    @property
    def embed_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == "open.spotify.com"]


def paged_playlist(total: int, page_size: int = 100) -> Callable[[int, httpx.Request], httpx.Response]:
    def page(offset: int, request: httpx.Request) -> httpx.Response:
        end = min(offset + page_size, total)
        return httpx.Response(200, json=gql_playlist([gql_track(n) for n in range(offset, end)], total))

    return page


class Harness:
    def __init__(self, fake: FakeSpotify, now: list[float]) -> None:
        self.fake = fake
        self.now = now
        self.sleeps: list[float] = []
        self.provider = SpotifyImportProvider(
            transport=httpx.MockTransport(fake), clock=lambda: self.now[0], sleep=self._sleep
        )

    async def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


@pytest.fixture
def fake() -> FakeSpotify:
    return FakeSpotify()


@pytest.fixture
def harness(fake: FakeSpotify) -> Harness:
    return Harness(fake, now=[1_000.0])


# --- U-P1: validación de la URL ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (f"https://open.spotify.com/playlist/{PLAYLIST_ID}", SpotifyKind.PLAYLIST),
        (f"open.spotify.com/playlist/{PLAYLIST_ID}", SpotifyKind.PLAYLIST),
        (f"https://open.spotify.com/intl-es/playlist/{PLAYLIST_ID}?si=abc123", SpotifyKind.PLAYLIST),
        (f"https://open.spotify.com/intl-pt-br/album/{PLAYLIST_ID}#frag", SpotifyKind.ALBUM),
        (f"  https://open.spotify.com/track/{PLAYLIST_ID}?si=x  ", SpotifyKind.TRACK),
        (f"spotify:playlist:{PLAYLIST_ID}", SpotifyKind.PLAYLIST),
        (f"spotify:album:{PLAYLIST_ID}", SpotifyKind.ALBUM),
        (f"spotify:track:{PLAYLIST_ID}", SpotifyKind.TRACK),
    ],
)
def test_url_valida_devuelve_tipo_e_id(text: str, kind: SpotifyKind) -> None:
    ref = parse_spotify_url(text)
    assert ref.kind is kind
    assert ref.source_id == PLAYLIST_ID


@pytest.mark.parametrize(
    "text",
    [
        f"https://open.spotify.com/artist/{PLAYLIST_ID}",
        f"https://open.spotify.com/episode/{PLAYLIST_ID}",
        f"https://open.spotify.com/show/{PLAYLIST_ID}",
        f"spotify:artist:{PLAYLIST_ID}",
        f"https://evil.example/playlist/{PLAYLIST_ID}",
        f"https://open.spotify.com.evil.example/playlist/{PLAYLIST_ID}",
        f"https://open.spotify.com@evil.example/playlist/{PLAYLIST_ID}",
        f"https://evil.example/open.spotify.com/playlist/{PLAYLIST_ID}",
        f"http://open.spotify.com/playlist/{PLAYLIST_ID}",
        f"https://open.spotify.com/intl-/playlist/{PLAYLIST_ID}",
        f"https://open.spotify.com/intl-abcdef/playlist/{PLAYLIST_ID}",
        f"https://open.spotify.com/playlist/{PLAYLIST_ID[:21]}",
        f"https://open.spotify.com/playlist/{PLAYLIST_ID}x",
        f"spotify:playlist:{PLAYLIST_ID[:21]}",
        f"spotify:playlist:{PLAYLIST_ID}x",
        "https://spotify.link/abcdef",
        "https://open.spotify.com/playlist/",
        f"https://open.spotify.com/playlist/{PLAYLIST_ID}\nhttps://evil.example",
        "",
        "not a url",
    ],
)
def test_url_no_soportada_se_rechaza(text: str) -> None:
    with pytest.raises(PlaylistImportError) as info:
        parse_spotify_url(text)
    assert info.value.code is ImportErrorCode.URL_UNSUPPORTED


def test_url_de_513_caracteres_se_rechaza_y_de_512_no() -> None:
    prefix = f"https://open.spotify.com/playlist/{PLAYLIST_ID}?si="
    assert parse_spotify_url(prefix + "a" * (512 - len(prefix))).source_id == PLAYLIST_ID
    with pytest.raises(PlaylistImportError) as info:
        parse_spotify_url(prefix + "a" * (513 - len(prefix)))
    assert info.value.code is ImportErrorCode.URL_UNSUPPORTED


def test_el_error_de_url_no_contiene_la_url_pegada() -> None:
    pasted = "https://evil.example/secret-path-xyz"
    with pytest.raises(PlaylistImportError) as info:
        parse_spotify_url(pasted)
    assert "secret-path-xyz" not in str(info.value)
    assert "secret-path-xyz" not in repr(info.value)


# --- fixtures sintéticos de extremo a extremo -----------------------------------------


async def test_lectura_completa_con_los_ficheros_sinteticos(harness: Harness, fake: FakeSpotify) -> None:
    html = (FIXTURES / "embed_playlist.html").read_text(encoding="utf-8")
    page = json.loads((FIXTURES / "pathfinder_page.json").read_text(encoding="utf-8"))
    fake.embed = lambda: httpx.Response(200, text=html)
    fake.page = lambda offset, request: httpx.Response(200, json=page)

    result = await harness.provider.read_playlist(PLAYLIST_ID)

    assert result.retrieval_path is RetrievalPath.GRAPHQL
    assert result.completeness is Completeness.COMPLETE
    assert result.declared_total == 4
    assert [t.title for t in result.tracks] == ["Song One", "Song Four"]
    assert [t.position for t in result.tracks] == [0, 1]
    assert result.tracks[0].artists == ("Artist A", "Artist B")
    assert result.tracks[0].album == "Album One"
    assert result.tracks[0].duration_ms == 215000
    assert result.tracks[1].explicit is True
    assert (result.skipped_local, result.skipped_episode) == (1, 1)
    assert result.name == "Synthetic Mix"
    assert result.description == "A synthetic description"
    assert result.owner_name == "Synthetic Owner"
    assert result.revision_id == "rev-synthetic-1"
    assert harness.sleeps == []


async def test_peticiones_a_hosts_fijos_con_los_parametros_de_la_spec(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = paged_playlist(3)
    await harness.provider.read_playlist(PLAYLIST_ID)

    embed = fake.embed_requests[0]
    assert str(embed.url) == f"https://open.spotify.com/embed/playlist/{PLAYLIST_ID}"
    assert "Chrome" in embed.headers["User-Agent"]
    assert embed.headers["Accept-Language"] == "en-US,en;q=0.9"
    page = fake.page_requests[0]
    assert page.url.path == "/pathfinder/v1/query"
    assert page.url.params["operationName"] == "fetchPlaylist"
    assert json.loads(page.url.params["variables"]) == {
        "uri": f"spotify:playlist:{PLAYLIST_ID}",
        "offset": 0,
        "limit": 100,
        "enableWatchFeedEntrypoint": False,
        "includeEpisodeContentRatingsV2": False,
    }
    extensions = json.loads(page.url.params["extensions"])
    assert extensions == {"persistedQuery": {"version": 1, "sha256Hash": FETCH_PLAYLIST_HASH}}
    assert page.headers["Authorization"] == f"Bearer {TOKEN}"
    assert page.headers["app-platform"] == "WebPlayer"


async def test_cabecera_con_primera_pagina_y_muestra_de_diez(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = paged_playlist(150)
    head = await harness.provider.read_playlist_head(PLAYLIST_ID)

    assert len(fake.page_requests) == 1
    assert head.declared_total == 150
    assert len(head.sample) == 10
    assert head.owner_name == "Owner"
    assert head.retrieval_path is RetrievalPath.GRAPHQL


# --- U-P2: paginación y lectura completa o fallo entero -------------------------------


async def test_150_pistas_se_leen_en_dos_paginas_en_orden(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = paged_playlist(150)
    result = await harness.provider.read_playlist(PLAYLIST_ID)

    assert [json.loads(r.url.params["variables"])["offset"] for r in fake.page_requests] == [0, 100]
    assert result.pages_read == 2
    assert len(result.tracks) == 150
    assert [t.title for t in result.tracks] == [f"Song {n}" for n in range(150)]
    assert [t.position for t in result.tracks] == list(range(150))


async def test_el_offset_avanza_por_lo_recibido_no_por_el_limite(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = paged_playlist(150, page_size=60)
    result = await harness.provider.read_playlist(PLAYLIST_ID)

    assert [json.loads(r.url.params["variables"])["offset"] for r in fake.page_requests] == [0, 60, 120]
    assert len(result.tracks) == 150


async def test_total_mayor_que_lo_leido_es_incompleto(harness: Harness, fake: FakeSpotify) -> None:
    def page(offset: int, request: httpx.Request) -> httpx.Response:
        items = [gql_track(n) for n in range(100)] if offset == 0 else []
        return httpx.Response(200, json=gql_playlist(items, 150))

    fake.page = page
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.INCOMPLETE_RESULT


async def test_demasiado_grande_falla_antes_de_paginar(fake: FakeSpotify) -> None:
    fake.page = paged_playlist(10_001)
    provider = SpotifyImportProvider(transport=httpx.MockTransport(fake))
    with pytest.raises(PlaylistImportError) as info:
        await provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.TOO_LARGE
    assert len(fake.page_requests) == 1


async def test_embed_de_100_exactas_es_incompleto(harness: Harness, fake: FakeSpotify) -> None:
    fake.embed = lambda: httpx.Response(200, text=embed_html(rows=[embed_row(n) for n in range(100)]))
    fake.page = lambda offset, request: PERSISTED_QUERY_MISSING
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.INCOMPLETE_RESULT
    assert isinstance(info.value.__cause__, PlaylistImportError)
    assert info.value.__cause__.code is ImportErrorCode.PERSISTED_QUERY_NOT_FOUND


async def test_embed_de_50_es_valido_como_fallback(harness: Harness, fake: FakeSpotify) -> None:
    fake.embed = lambda: httpx.Response(200, text=embed_html(rows=[embed_row(n) for n in range(50)]))
    fake.page = lambda offset, request: PERSISTED_QUERY_MISSING

    result = await harness.provider.read_playlist(PLAYLIST_ID)

    assert result.retrieval_path is RetrievalPath.EMBED_FALLBACK
    assert result.declared_total == 50
    assert len(result.tracks) == 50
    assert result.tracks[0].artists == ("Artist A", "Artist B")
    assert result.tracks[0].album is None


async def test_fallback_sin_token_en_el_embed(harness: Harness, fake: FakeSpotify) -> None:
    fake.embed = lambda: httpx.Response(200, text=embed_html(rows=[embed_row(1)], token=None))
    result = await harness.provider.read_playlist(PLAYLIST_ID)
    assert result.retrieval_path is RetrievalPath.EMBED_FALLBACK
    assert fake.page_requests == []


async def test_embed_corto_pero_menor_que_el_total_declarado_es_incompleto(
    harness: Harness, fake: FakeSpotify
) -> None:
    def page(offset: int, request: httpx.Request) -> httpx.Response:
        if offset == 0:
            return httpx.Response(200, json=gql_playlist([gql_track(n) for n in range(100)], 150))
        return PERSISTED_QUERY_MISSING

    fake.embed = lambda: httpx.Response(200, text=embed_html(rows=[embed_row(n) for n in range(50)]))
    fake.page = page
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.INCOMPLETE_RESULT


async def test_embed_sin_script_o_sin_entidad(harness: Harness, fake: FakeSpotify) -> None:
    fake.embed = lambda: httpx.Response(200, text=embed_html(script=False))
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.EMBED_SHAPE_CHANGED

    broken = '<script id="__NEXT_DATA__">{"props":{}}</script>'
    fake.embed = lambda: httpx.Response(200, text=broken)
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.EMBED_SHAPE_CHANGED


async def test_embed_404_es_not_found(harness: Harness, fake: FakeSpotify) -> None:
    fake.embed = lambda: httpx.Response(404)
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.NOT_FOUND
    assert fake.page_requests == []


async def test_id_invalido_no_hace_peticiones(harness: Harness, fake: FakeSpotify) -> None:
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist("../../etc")
    assert info.value.code is ImportErrorCode.URL_UNSUPPORTED
    assert fake.requests == []


# --- U-P3: token --------------------------------------------------------------------


async def test_token_caducado_a_mitad_renueva_y_sigue(harness: Harness, fake: FakeSpotify) -> None:
    harness.now[0] = 1_000.0
    old_expiry_ms = int(1_000.0 * 1000) + 120_000
    embeds = iter(
        [
            embed_html(token="OLD-TOKEN", expires_ms=old_expiry_ms),
            embed_html(token="NEW-TOKEN", expires_ms=FAR_FUTURE_MS),
        ]
    )
    fake.embed = lambda: httpx.Response(200, text=next(embeds))
    inner = paged_playlist(150)

    def page(offset: int, request: httpx.Request) -> httpx.Response:
        if offset == 0:
            harness.now[0] += 100.0  # el token (con margen de 60 s) ya no sirve para la siguiente
        return inner(offset, request)

    fake.page = page
    result = await harness.provider.read_playlist(PLAYLIST_ID)

    assert len(result.tracks) == 150
    assert len(fake.embed_requests) == 2
    assert [r.headers["Authorization"] for r in fake.page_requests] == ["Bearer OLD-TOKEN", "Bearer NEW-TOKEN"]


async def test_un_401_renueva_una_vez_y_reintenta_esa_pagina(harness: Harness, fake: FakeSpotify) -> None:
    embeds = iter([embed_html(token="OLD-TOKEN"), embed_html(token="NEW-TOKEN")])
    fake.embed = lambda: httpx.Response(200, text=next(embeds))
    inner = paged_playlist(3)

    def page(offset: int, request: httpx.Request) -> httpx.Response:
        if request.headers["Authorization"] == "Bearer OLD-TOKEN":
            return httpx.Response(401)
        return inner(offset, request)

    fake.page = page
    result = await harness.provider.read_playlist(PLAYLIST_ID)
    assert len(result.tracks) == 3
    assert len(fake.page_requests) == 2


async def test_401_dos_veces_es_token_rechazado(harness: Harness, fake: FakeSpotify) -> None:
    # Con 100 filas el embed no sirve de fallback: sale INCOMPLETE con la causa a la vista.
    fake.embed = lambda: httpx.Response(200, text=embed_html(rows=[embed_row(n) for n in range(100)]))
    fake.page = lambda offset, request: httpx.Response(401)
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    cause = info.value.__cause__
    assert isinstance(cause, PlaylistImportError)
    assert cause.code is ImportErrorCode.TOKEN_REJECTED
    assert len(fake.page_requests) == 2


async def test_401_dos_veces_con_embed_corto_sirve_el_fallback(harness: Harness, fake: FakeSpotify) -> None:
    fake.embed = lambda: httpx.Response(200, text=embed_html(rows=[embed_row(1)]))
    fake.page = lambda offset, request: httpx.Response(403)
    result = await harness.provider.read_playlist(PLAYLIST_ID)
    assert result.retrieval_path is RetrievalPath.EMBED_FALLBACK


async def test_el_token_no_aparece_en_logs_ni_en_errores(
    harness: Harness, fake: FakeSpotify, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake.embed = lambda: httpx.Response(200, text=embed_html(rows=[embed_row(n) for n in range(100)]))
    fake.page = lambda offset, request: httpx.Response(401)
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)

    cause = info.value.__cause__
    for text in (caplog.text, str(info.value), repr(info.value), str(cause), repr(cause)):
        assert TOKEN not in text
    assert "Song 1" not in caplog.text

    fake.page = paged_playlist(3)
    await harness.provider.read_playlist(PLAYLIST_ID)
    assert TOKEN not in caplog.text
    assert "spotify_import: id=" in caplog.text


# --- U-P4: clasificación, reintentos, redirecciones -----------------------------------


def _one_item_playlist(fake: FakeSpotify, data: dict, total: int = 1) -> None:
    fake.page = lambda offset, request: httpx.Response(
        200, json=gql_playlist([gql_data_item(data)] if offset == 0 else [], total)
    )


TRACK_DATA = gql_track(7)["itemV2"]["data"]


@pytest.mark.parametrize(
    ("data", "local", "episode"),
    [
        ({"__typename": "Track", "uri": "spotify:local:a::b::c::1", "name": "x"}, 1, 0),
        ({"__typename": "Track", "uri": "spotify:episode:" + track_id(5), "name": "x"}, 0, 1),
        ({"__typename": "LocalTrack", "name": "x"}, 1, 0),
        ({"__typename": "Episode", "name": "x"}, 0, 1),
        ({"__typename": "Podcast", "uri": "spotify:local:a::b::c::1"}, 1, 0),
    ],
)
async def test_locales_y_episodios_se_cuentan_y_no_son_pistas(
    harness: Harness, fake: FakeSpotify, data: dict, local: int, episode: int
) -> None:
    _one_item_playlist(fake, data)
    result = await harness.provider.read_playlist(PLAYLIST_ID)
    assert result.tracks == ()
    assert (result.skipped_local, result.skipped_episode) == (local, episode)


@pytest.mark.parametrize(
    "data",
    [
        {"__typename": "Banner", "name": "x"},
        {"name": "x"},
        {"__typename": "Track", "uri": "spotify:show:" + track_id(5), "name": "x"},
        {"__typename": "Track", "uri": "https://example.invalid/x", "name": "x"},
        {"__typename": "Track", "uri": 42, "name": "x"},
        {"__typename": "Track", "uri": "spotify:track:" + track_id(5)},
        {"__typename": "Track", "uri": "spotify:track:short", "name": "x"},
        {"__typename": "Track", "name": "no uri, typename Track: sin identidad"},
    ],
)
async def test_tipo_desconocido_o_pista_sin_nombre_es_provider_changed(
    harness: Harness, fake: FakeSpotify, data: dict
) -> None:
    _one_item_playlist(fake, data)
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.PROVIDER_CHANGED


async def test_item_sin_datos_es_provider_changed(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = lambda offset, request: httpx.Response(200, json=gql_playlist([{"uid": "z"}], 1))
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.PROVIDER_CHANGED


async def test_respuesta_con_forma_rota_es_provider_changed(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = lambda offset, request: httpx.Response(200, json={"data": {"other": 1}})
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.PROVIDER_CHANGED


async def test_429_respeta_retry_after_y_luego_sigue(harness: Harness, fake: FakeSpotify) -> None:
    inner = paged_playlist(3)
    answers = iter([429, 200])

    def page(offset: int, request: httpx.Request) -> httpx.Response:
        if next(answers) == 429:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return inner(offset, request)

    fake.page = page
    result = await harness.provider.read_playlist(PLAYLIST_ID)
    assert len(result.tracks) == 3
    assert harness.sleeps == [2.0]


async def test_429_agotado_tras_tres_reintentos_y_retry_after_acotado(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = lambda offset, request: httpx.Response(429, headers={"Retry-After": "999"})
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.RATE_LIMITED
    assert harness.sleeps == [30.0, 30.0, 30.0]
    assert len(fake.page_requests) == 4


async def test_5xx_con_backoff_1_2_4_y_luego_falla_entera(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = lambda offset, request: httpx.Response(503)
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.UPSTREAM_UNAVAILABLE
    assert harness.sleeps == [1.0, 2.0, 4.0]
    assert len(fake.page_requests) == 4


async def test_timeout_se_reintenta_y_agotado_falla(harness: Harness, fake: FakeSpotify) -> None:
    def page(offset: int, request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    fake.page = page
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.UPSTREAM_UNAVAILABLE
    assert harness.sleeps == [1.0, 2.0, 4.0]


async def test_fallo_en_la_segunda_pagina_falla_entera_sin_resultado_parcial(
    harness: Harness, fake: FakeSpotify
) -> None:
    inner = paged_playlist(150)

    def page(offset: int, request: httpx.Request) -> httpx.Response:
        return inner(offset, request) if offset == 0 else httpx.Response(500)

    fake.page = page
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.UPSTREAM_UNAVAILABLE


async def test_redireccion_a_otro_host_se_rechaza_sin_seguirla(fake: FakeSpotify) -> None:
    requested_hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_hosts.append(request.url.host)
        if request.url.host == "open.spotify.com":
            return httpx.Response(302, headers={"Location": "https://evil.example/steal"})
        return httpx.Response(200, text="should never be fetched")

    provider = SpotifyImportProvider(transport=httpx.MockTransport(handler))
    with pytest.raises(PlaylistImportError) as info:
        await provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.REDIRECT_REJECTED
    assert requested_hosts == ["open.spotify.com"]


async def test_cuerpo_de_embed_por_encima_de_5mb_se_corta(harness: Harness, fake: FakeSpotify) -> None:
    fake.embed = lambda: httpx.Response(200, content=b"x" * (5 * 1024 * 1024 + 1))
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.PROVIDER_CHANGED


# --- U-P5: recortes y mixes ---------------------------------------------------------


async def test_recorte_por_puntos_de_codigo_con_emoji_en_el_borde(harness: Harness, fake: FakeSpotify) -> None:
    name = "a" * 99 + "\U0001f600" + "tail"
    description = "d" * 299 + "\U0001f600" + "tail"
    fake.page = lambda offset, request: httpx.Response(
        200, json=gql_playlist([], 0, name=name, description=description)
    )
    result = await harness.provider.read_playlist(PLAYLIST_ID)

    assert result.name == "a" * 99 + "\U0001f600"
    assert len(result.name) == 100
    assert result.name_truncated is True
    assert result.description == "d" * 299 + "\U0001f600"
    assert result.description_truncated is True


async def test_nombre_de_exactamente_100_no_se_marca_recortado(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = lambda offset, request: httpx.Response(
        200, json=gql_playlist([], 0, name="\U0001f600" * 100, description="d" * 300)
    )
    result = await harness.provider.read_playlist(PLAYLIST_ID)
    assert result.name == "\U0001f600" * 100
    assert result.name_truncated is False
    assert result.description_truncated is False


@pytest.mark.parametrize(
    ("source_id", "expected"),
    [
        ("37i9dQZF1E39abcdefghij", True),
        ("37i9dQZEVXcQ9COmYvdajy", True),
        (PLAYLIST_ID, False),
        ("37i9dQZF1DXcBWIGoYBM5M", False),
    ],
)
def test_mix_personalizado_por_prefijo(source_id: str, expected: bool) -> None:
    assert is_personalized_mix(source_id) is expected


async def test_el_resultado_marca_el_mix(harness: Harness, fake: FakeSpotify) -> None:
    fake.page = lambda offset, request: httpx.Response(200, json=gql_playlist([], 0))
    mix = await harness.provider.read_playlist("37i9dQZF1E39abcdefghij")
    normal = await harness.provider.read_playlist(PLAYLIST_ID)
    assert mix.is_personalized_mix is True
    assert normal.is_personalized_mix is False


async def test_un_fallo_de_decodificacion_es_upstream_unavailable(harness: Harness, fake: FakeSpotify) -> None:
    def page(offset: int, request: httpx.Request) -> httpx.Response:
        raise httpx.DecodingError("gzip roto", request=request)

    fake.page = page
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.UPSTREAM_UNAVAILABLE


async def test_json_anidado_hasta_el_recursion_error_es_embed_shape_changed(
    harness: Harness, fake: FakeSpotify
) -> None:
    deep = '<script id="__NEXT_DATA__">' + "[" * 200_000 + "</script>"
    fake.embed = lambda: httpx.Response(200, text=deep)
    with pytest.raises(PlaylistImportError) as info:
        await harness.provider.read_playlist(PLAYLIST_ID)
    assert info.value.code is ImportErrorCode.EMBED_SHAPE_CHANGED
