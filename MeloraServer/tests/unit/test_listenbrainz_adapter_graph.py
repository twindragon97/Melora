"""Segunda mitad del adaptador (etiquetas, grabaciones por etiqueta, metadatos, duracion) sin red real."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from melora.platform.service_pacer import ServicePacer
from melora.providers.listenbrainz import (
    RECORDING_METADATA_BATCH_SIZE,
    SMALL_RESPONSE_MAX_BODY_BYTES,
    ArtistTag,
    ListenBrainzAdapter,
    ListenBrainzStatus,
    RecordingMetadata,
    TagRecording,
)

ARTIST = "66c662b6-6e2f-4930-8610-912e24c63ed1"
RECORDING = "11111111-aaaa-4bbb-8ccc-222222222222"


def _mbid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[tuple[str, float]] = []

    def clock(self) -> float:
        return self.now

    def sleeper(self, label: str) -> Callable[[float], object]:
        async def sleep(seconds: float) -> None:
            self.sleeps.append((label, seconds))
            self.now += seconds

        return sleep


def _adapter(
    handler: Callable[[httpx.Request], httpx.Response], clock: _Clock | None = None
) -> ListenBrainzAdapter:
    clock = clock or _Clock()
    return ListenBrainzAdapter(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        pacer=ServicePacer(clock=clock.clock, sleep=clock.sleeper("listenbrainz")),
        musicbrainz_pacer=ServicePacer(clock=clock.clock, sleep=clock.sleeper("musicbrainz")),
        version="1.2.3",
    )


def _json(body: object, status: int = 200, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(body).encode(), headers=headers)


# --- artist_tags ---------------------------------------------------------------------------------


async def test_etiquetas_une_generos_y_tags_sin_repetir_y_gana_el_recuento_del_genero() -> None:
    body = {
        "name": "AC/DC",
        "genres": [{"id": "g1", "name": "hard rock", "count": 50, "disambiguation": ""}, {"name": "rock", "count": 19}],
        "tags": [{"name": "Hard Rock", "count": 7}, {"name": "australian", "count": 3}, {"name": "rock", "count": 99}],
    }
    result = await _adapter(lambda request: _json(body)).artist_tags(ARTIST)
    assert result.status is ListenBrainzStatus.OK
    assert result.tags == (ArtistTag("hard rock", 50), ArtistTag("rock", 19), ArtistTag("australian", 3))


async def test_etiquetas_pide_musicbrainz_con_user_agent_y_sin_cabecera_de_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json({"tags": [{"name": "x", "count": 1}]})

    await _adapter(handler).artist_tags(ARTIST.upper())
    (request,) = seen
    assert request.url.host == "musicbrainz.org"
    assert request.url.path == f"/ws/2/artist/{ARTIST}"
    assert request.url.params["inc"] == "tags+genres"
    assert request.url.params["fmt"] == "json"
    assert request.headers["User-Agent"] == "Melora/1.2.3 ( https://github.com/twindragon97/Melora )"
    assert "Authorization" not in request.headers


async def test_etiquetas_salta_entradas_sin_nombre_o_sin_votos_y_sin_ninguna_es_not_found() -> None:
    body = {"tags": [{"name": "", "count": 4}, {"name": "a", "count": 0}, {"name": "b", "count": -2}, {"count": 3}, 5]}
    result = await _adapter(lambda request: _json(body)).artist_tags(ARTIST)
    assert result.status is ListenBrainzStatus.NOT_FOUND


@pytest.mark.parametrize("body", [[], "x", {"tags": "no"}, {"genres": {"a": 1}}])
async def test_etiquetas_con_forma_inesperada_es_malformed(body: object) -> None:
    result = await _adapter(lambda request: _json(body)).artist_tags(ARTIST)
    assert result.status is ListenBrainzStatus.MALFORMED


@pytest.mark.parametrize("artist", ["", "   ", "no-es-un-uuid", "../recording/x", f"{ARTIST}/../x"])
async def test_etiquetas_con_mbid_vacio_o_invalido_no_hace_ninguna_peticion(artist: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _json({})

    with pytest.raises(ValueError, match="MBID debe ser un UUID"):
        await _adapter(handler).artist_tags(artist)
    assert calls == []


async def test_etiquetas_con_503_de_musicbrainz_es_rate_limited_y_aplaza_solo_su_limitador() -> None:
    clock = _Clock()
    responses = iter(
        [httpx.Response(503, headers={"Retry-After": "4"}), _json({"tags": [{"name": "a", "count": 1}]})]
    )
    adapter = _adapter(lambda request: next(responses), clock)
    first = await adapter.artist_tags(ARTIST)
    assert first.status is ListenBrainzStatus.RATE_LIMITED
    assert first.retry_after_seconds == 4.0
    second = await adapter.artist_tags(ARTIST)
    assert second.status is ListenBrainzStatus.OK
    assert clock.sleeps == [("musicbrainz", 4.0)]


async def test_etiquetas_con_429_404_5xx_y_tope() -> None:
    assert (
        await _adapter(lambda request: httpx.Response(429)).artist_tags(ARTIST)
    ).status is ListenBrainzStatus.RATE_LIMITED
    assert (
        await _adapter(lambda request: httpx.Response(404)).artist_tags(ARTIST)
    ).status is ListenBrainzStatus.NOT_FOUND
    assert (
        await _adapter(lambda request: httpx.Response(502)).artist_tags(ARTIST)
    ).status is ListenBrainzStatus.UNAVAILABLE
    huge = httpx.Response(200, content=b" " * (SMALL_RESPONSE_MAX_BODY_BYTES + 1))
    assert (await _adapter(lambda request: huge).artist_tags(ARTIST)).status is ListenBrainzStatus.TOO_LARGE


async def test_un_503_de_listenbrainz_sigue_siendo_unavailable() -> None:
    result = await _adapter(lambda request: httpx.Response(503)).tag_recordings("rock", count=5)
    assert result.status is ListenBrainzStatus.UNAVAILABLE


# --- tag_recordings ------------------------------------------------------------------------------


async def test_grabaciones_por_etiqueta_pide_la_forma_medida_y_devuelve_los_mbid() -> None:
    seen: list[httpx.Request] = []
    body = [
        {"recording_mbid": _mbid(1), "percent": 0.5, "source": "artist", "tag_count": 12},
        {"recording_mbid": _mbid(2), "percent": 0.4, "source": "release-group"},
        {"recording_mbid": _mbid(1), "source": "artist", "tag_count": 3},
        {"recording_mbid": "roto"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json(body)

    result = await _adapter(handler).tag_recordings("hard rock", count=10)
    assert result.status is ListenBrainzStatus.OK
    assert result.recordings == (TagRecording(_mbid(1), 12), TagRecording(_mbid(2), None))
    (request,) = seen
    assert request.url.host == "api.listenbrainz.org"
    assert request.url.path == "/1/lb-radio/tags"
    assert dict(request.url.params) == {
        "tag": "hard rock",
        "operator": "or",
        "pop_begin": "0",
        "pop_end": "100",
        "count": "10",
    }
    assert "Authorization" not in request.headers


async def test_grabaciones_por_etiqueta_recorta_a_count() -> None:
    body = [{"recording_mbid": _mbid(n)} for n in range(1, 9)]
    result = await _adapter(lambda request: _json(body)).tag_recordings("rock", count=3)
    assert [r.recording_mbid for r in result.recordings] == [_mbid(1), _mbid(2), _mbid(3)]


async def test_grabaciones_por_etiqueta_formas_y_estados() -> None:
    assert (await _adapter(lambda r: _json([])).tag_recordings("a", count=1)).status is ListenBrainzStatus.NOT_FOUND
    assert (await _adapter(lambda r: _json({"x": 1})).tag_recordings("a", count=1)).status is ListenBrainzStatus.MALFORMED
    assert (await _adapter(lambda r: _json([{"x": 1}])).tag_recordings("a", count=1)).status is ListenBrainzStatus.MALFORMED
    assert (await _adapter(lambda r: httpx.Response(400)).tag_recordings("a", count=1)).status is ListenBrainzStatus.MALFORMED
    limited = await _adapter(lambda r: httpx.Response(429, headers={"Retry-After": "2"})).tag_recordings("a", count=1)
    assert (limited.status, limited.retry_after_seconds) == (ListenBrainzStatus.RATE_LIMITED, 2.0)


@pytest.mark.parametrize(("tag", "count"), [("", 5), ("   ", 5), ("rock", 0)])
async def test_grabaciones_por_etiqueta_con_argumentos_invalidos_lanza(tag: str, count: int) -> None:
    with pytest.raises(ValueError, match="tag no puede estar vacia|count debe ser al menos 1"):
        await _adapter(lambda request: _json([])).tag_recordings(tag, count=count)


# --- recording_metadata --------------------------------------------------------------------------


def _entry(title: object, length: object = 200000, artist: object = "Queen") -> dict[str, object]:
    recording: dict[str, object] = {"name": title}
    if length is not None:
        recording["length"] = length
    return {"recording": recording, "artist": {"name": artist, "artists": [{"artist_mbid": ARTIST}]}}


def _metadata_handler(titles: dict[str, object], seen: list[httpx.Request]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        asked = json.loads(request.content)["recording_mbids"]
        return _json({mbid: _entry(titles.get(mbid, f"t-{mbid[-4:]}")) for mbid in asked})

    return handler


async def test_metadatos_parte_en_lotes_de_100_y_manda_post_sin_token() -> None:
    seen: list[httpx.Request] = []
    mbids = [_mbid(n) for n in range(1, 251)]
    result = await _adapter(_metadata_handler({}, seen)).recording_metadata(mbids)
    assert result.status is ListenBrainzStatus.OK
    assert len(result.recordings) == 250
    assert [len(json.loads(r.content)["recording_mbids"]) for r in seen] == [100, 100, 50]
    assert RECORDING_METADATA_BATCH_SIZE == 100
    assert all(r.method == "POST" and r.url.path == "/1/metadata/recording/" for r in seen)
    assert json.loads(seen[0].content)["inc"] == "artist"
    assert all("Authorization" not in r.headers for r in seen)


async def test_metadatos_descarta_las_grabaciones_sin_titulo() -> None:
    mbids = [_mbid(1), _mbid(2), _mbid(3), _mbid(4)]
    titles = {_mbid(2): None, _mbid(3): "", _mbid(4): "   "}
    result = await _adapter(_metadata_handler(titles, [])).recording_metadata(mbids)
    assert [r.recording_mbid for r in result.recordings] == [_mbid(1)]


async def test_metadatos_con_length_ausente_es_none_y_trae_titulo_y_artista() -> None:
    body = {_mbid(1): _entry("Bohemian Rhapsody", length=None), _mbid(2): _entry("Radio Ga Ga", length=343000)}
    result = await _adapter(lambda request: _json(body)).recording_metadata([_mbid(1), _mbid(2)])
    assert result.recordings == (
        RecordingMetadata(_mbid(1), "Bohemian Rhapsody", "Queen", None),
        RecordingMetadata(_mbid(2), "Radio Ga Ga", "Queen", 343000),
    )


async def test_metadatos_ignora_claves_no_pedidas_artista_ausente_y_longitud_invalida() -> None:
    body = {
        _mbid(1): {"recording": {"name": "Solo titulo", "length": True}},
        _mbid(9): _entry("No pedida"),
        "no-uuid": _entry("Rota"),
    }
    result = await _adapter(lambda request: _json(body)).recording_metadata([_mbid(1)])
    assert result.recordings == (RecordingMetadata(_mbid(1), "Solo titulo", None, None),)


async def test_metadatos_ignora_mbid_invalidos_y_repetidos_y_sin_ninguno_no_pide_nada() -> None:
    seen: list[httpx.Request] = []
    await _adapter(_metadata_handler({}, seen)).recording_metadata([_mbid(1), _mbid(1).upper(), "x", ""])
    assert json.loads(seen[0].content)["recording_mbids"] == [_mbid(1)]
    seen.clear()
    result = await _adapter(_metadata_handler({}, seen)).recording_metadata(["x", ""])
    assert result.status is ListenBrainzStatus.NOT_FOUND
    assert seen == []


async def test_metadatos_sin_ningun_titulo_es_not_found_y_forma_rota_es_malformed() -> None:
    nameless = {_mbid(1): _entry(None)}
    assert (
        await _adapter(lambda r: _json(nameless)).recording_metadata([_mbid(1)])
    ).status is ListenBrainzStatus.NOT_FOUND
    assert (
        await _adapter(lambda r: _json([1])).recording_metadata([_mbid(1)])
    ).status is ListenBrainzStatus.MALFORMED


async def test_metadatos_con_un_lote_fallido_devuelve_lo_reunido_y_el_estado_del_fallo() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 2:
            return httpx.Response(429, headers={"Retry-After": "7"})
        asked = json.loads(request.content)["recording_mbids"]
        return _json({mbid: _entry("t") for mbid in asked})

    result = await _adapter(handler).recording_metadata([_mbid(n) for n in range(1, 251)])
    assert result.status is ListenBrainzStatus.RATE_LIMITED
    assert result.retry_after_seconds == 7.0
    assert len(result.recordings) == 100
    assert calls == 2


async def test_metadatos_cuerpo_sobre_el_tope_es_too_large() -> None:
    huge = httpx.Response(200, content=b" " * (SMALL_RESPONSE_MAX_BODY_BYTES + 1))
    result = await _adapter(lambda request: huge).recording_metadata([_mbid(1)])
    assert result.status is ListenBrainzStatus.TOO_LARGE


# --- recording_length ----------------------------------------------------------------------------


async def test_duracion_lee_length_de_musicbrainz_y_su_ausencia_es_none() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json({"id": RECORDING, "title": "T", "length": 482000})

    found = await _adapter(handler).recording_length(RECORDING)
    assert (found.status, found.length_ms) == (ListenBrainzStatus.OK, 482000)
    assert seen[0].url.host == "musicbrainz.org"
    assert seen[0].url.path == f"/ws/2/recording/{RECORDING}"
    assert seen[0].url.params["fmt"] == "json"
    missing = await _adapter(lambda r: _json({"title": "T"})).recording_length(RECORDING)
    assert (missing.status, missing.length_ms) == (ListenBrainzStatus.OK, None)
    nulled = await _adapter(lambda r: _json({"length": None})).recording_length(RECORDING)
    assert (nulled.status, nulled.length_ms) == (ListenBrainzStatus.OK, None)


async def test_duracion_estados_y_mbid_vacio() -> None:
    assert (await _adapter(lambda r: httpx.Response(404)).recording_length(RECORDING)).status is ListenBrainzStatus.NOT_FOUND
    assert (await _adapter(lambda r: _json([1])).recording_length(RECORDING)).status is ListenBrainzStatus.MALFORMED
    assert (await _adapter(lambda r: httpx.Response(500)).recording_length(RECORDING)).status is ListenBrainzStatus.UNAVAILABLE
    limited = await _adapter(lambda r: httpx.Response(503, headers={"Retry-After": "1"})).recording_length(RECORDING)
    assert (limited.status, limited.retry_after_seconds) == (ListenBrainzStatus.RATE_LIMITED, 1.0)
    with pytest.raises(ValueError, match="MBID debe ser un UUID"):
        await _adapter(lambda r: _json({})).recording_length("")


async def test_duracion_y_etiquetas_comparten_el_limitador_de_musicbrainz_y_no_el_de_listenbrainz() -> None:
    clock = _Clock()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.listenbrainz.org":
            return _json([{"recording_mbid": _mbid(1)}])
        return _json({"length": 1, "tags": [{"name": "a", "count": 1}]})

    adapter = _adapter(handler, clock)
    await adapter.artist_tags(ARTIST)
    await adapter.tag_recordings("rock", count=1)
    await adapter.recording_length(RECORDING)
    assert clock.sleeps == [("musicbrainz", 1.0)]
