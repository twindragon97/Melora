"""Adaptador de ListenBrainz con `httpx.MockTransport`: sin ninguna peticion real."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable

import httpx
import pytest

from melora.platform.service_pacer import ServicePacer
from melora.providers.listenbrainz import (
    SIMILAR_ARTISTS_ALGORITHM,
    SIMILAR_ARTISTS_MAX_BODY_BYTES,
    TOP_RECORDINGS_MAX_BODY_BYTES,
    ListenBrainzAdapter,
    ListenBrainzStatus,
    SimilarArtist,
    TopRecording,
)

ARTIST = "678d88b2-87b0-403b-b63d-5da7465aecc3"
TOKEN = "11111111-2222-3333-4444-555555555555"


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _adapter(
    handler: Callable[[httpx.Request], httpx.Response], clock: _Clock | None = None
) -> ListenBrainzAdapter:
    clock = clock or _Clock()
    pacer = ServicePacer(clock=clock.clock, sleep=clock.sleep)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ListenBrainzAdapter(client=client, pacer=pacer, version="1.2.3")


def _json(body: object, status: int = 200, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(body).encode(), headers=headers)


def _neighbour(mbid: str, name: str, score: object) -> dict[str, object]:
    return {"artist_mbid": mbid, "name": name, "comment": "", "type": "Group", "score": score}


# --- similar_artists -------------------------------------------------------------------------


async def test_similares_normaliza_el_score_al_maximo_de_la_respuesta() -> None:
    body = [_neighbour("a", "Pink Floyd", 11033), _neighbour("b", "The Beatles", 5516.5), _neighbour("c", "X", 3072)]
    result = await _adapter(lambda request: _json(body)).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.OK
    assert result.artists == (
        SimilarArtist("a", "Pink Floyd", 1.0),
        SimilarArtist("b", "The Beatles", 0.5),
        SimilarArtist("c", "X", 3072 / 11033),
    )


async def test_similares_pide_labs_con_el_algoritmo_y_el_user_agent() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json([_neighbour("a", "A", 1)])

    await _adapter(handler).similar_artists(ARTIST)
    (request,) = seen
    assert request.url.host == "labs.api.listenbrainz.org"
    assert request.url.path == "/similar-artists/json"
    assert request.url.params["artist_mbids"] == ARTIST
    assert request.url.params["algorithm"] == SIMILAR_ARTISTS_ALGORITHM
    assert request.headers["User-Agent"] == "Melora/1.2.3 ( https://github.com/twindragon97/Melora )"
    assert "Authorization" not in request.headers
    assert request.extensions["timeout"]["read"] >= 60.0


@pytest.mark.parametrize(
    "neighbours",
    [
        [_neighbour("a", "A", None)],
        [{"artist_mbid": "a", "name": "A"}],
        [_neighbour("a", "A", "9")],
        [_neighbour("a", "A", True)],
        [_neighbour("a", "A", 0)],
        [_neighbour("a", "A", -3)],
        [_neighbour("a", "A", 5), _neighbour("b", "B", 0)],
        [_neighbour("", "A", 5)],
        ["no es un objeto"],
    ],
)
async def test_similares_con_score_ausente_o_no_positivo_es_malformed(neighbours: list[object]) -> None:
    result = await _adapter(lambda request: _json(neighbours)).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.MALFORMED
    assert result.artists == ()


@pytest.mark.parametrize("body", [{"artists": []}, "texto", 5])
async def test_similares_que_no_es_una_lista_es_malformed(body: object) -> None:
    result = await _adapter(lambda request: _json(body)).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.MALFORMED


async def test_similares_con_json_roto_es_malformed() -> None:
    result = await _adapter(lambda request: httpx.Response(200, content=b"{rota")).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.MALFORMED


async def test_similares_lista_vacia_es_not_found() -> None:
    result = await _adapter(lambda request: _json([])).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.NOT_FOUND


async def test_similares_404_es_not_found() -> None:
    result = await _adapter(lambda request: httpx.Response(404)).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.NOT_FOUND


async def test_similares_cuerpo_sobre_el_tope_es_too_large() -> None:
    big = httpx.Response(200, content=b"[" + b" " * SIMILAR_ARTISTS_MAX_BODY_BYTES + b"]")
    result = await _adapter(lambda request: big).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.TOO_LARGE


async def test_similares_un_401_sin_token_no_es_token_rejected() -> None:
    result = await _adapter(lambda request: httpx.Response(401)).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.MALFORMED


# --- top_recordings ----------------------------------------------------------------------------


def _rec_mbid(index: int) -> str:
    return str(uuid.UUID(int=index))


def _recording(index: int, length: object = 200_000) -> dict[str, object]:
    return {
        "recording_mbid": _rec_mbid(index),
        "recording_name": f"Cancion {index}",
        "artist_name": "Led Zeppelin",
        "length": length,
        "total_listen_count": 1000 - index,
    }


async def test_top_sin_token_no_hace_ninguna_peticion() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _json([_recording(1)])

    adapter = _adapter(handler)
    for token in (None, "", "   "):
        result = await adapter.top_recordings(ARTIST, token=token, limit=5)
        assert result.status is ListenBrainzStatus.NO_TOKEN
        assert result.recordings == ()
    assert calls == []


async def test_top_manda_el_token_en_la_cabecera_y_recorta_al_limite() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json([_recording(i) for i in range(1, 51)])

    result = await _adapter(handler).top_recordings(ARTIST, token=TOKEN, limit=3)
    (request,) = seen
    assert request.url.host == "api.listenbrainz.org"
    assert request.url.path == f"/1/popularity/top-recordings-for-artist/{ARTIST}"
    assert request.headers["Authorization"] == f"Token {TOKEN}"
    assert request.headers["User-Agent"] == "Melora/1.2.3 ( https://github.com/twindragon97/Melora )"
    assert result.status is ListenBrainzStatus.OK
    assert result.recordings == (
        TopRecording(_rec_mbid(1), "Cancion 1", 200_000, 1),
        TopRecording(_rec_mbid(2), "Cancion 2", 200_000, 2),
        TopRecording(_rec_mbid(3), "Cancion 3", 200_000, 3),
    )


async def test_top_acepta_un_cuerpo_de_un_mega_y_la_duracion_ausente_es_none() -> None:
    rows = [_recording(i) for i in range(1, 6)]
    rows[1].pop("length")
    rows[2]["length"] = None
    rows[3]["length"] = 0
    padding = httpx.Response(200, content=json.dumps(rows + [{"x": "y" * 1_100_000}]).encode())
    result = await _adapter(lambda request: padding).top_recordings(ARTIST, token=TOKEN, limit=10)
    assert result.status is ListenBrainzStatus.OK
    assert [recording.length_ms for recording in result.recordings] == [200_000, None, None, None, 200_000]
    assert [recording.rank for recording in result.recordings] == [1, 2, 3, 4, 5]


async def test_top_salta_filas_invalidas_y_numera_las_validas() -> None:
    rows = [_recording(1), {"recording_name": "sin mbid"}, "basura", _recording(2)]
    result = await _adapter(lambda request: _json(rows)).top_recordings(ARTIST, token=TOKEN, limit=10)
    assert [(r.recording_mbid, r.rank) for r in result.recordings] == [(_rec_mbid(1), 1), (_rec_mbid(2), 2)]


async def test_top_normaliza_el_mbid_de_la_grabacion_y_salta_el_que_no_es_uuid() -> None:
    rows = [_recording(1), {**_recording(2), "recording_mbid": "no-es-uuid"}]
    rows[0]["recording_mbid"] = str(rows[0]["recording_mbid"]).upper()
    result = await _adapter(lambda request: _json(rows)).top_recordings(ARTIST, token=TOKEN, limit=10)
    assert [r.recording_mbid for r in result.recordings] == [_rec_mbid(1)]


@pytest.mark.parametrize("artist", ["", "   ", "../../1/user/x?", f"{ARTIST}/../x"])
async def test_top_con_mbid_de_artista_invalido_no_hace_ninguna_peticion(artist: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _json([])

    with pytest.raises(ValueError, match="MBID debe ser un UUID"):
        await _adapter(handler).top_recordings(artist, token=TOKEN, limit=5)
    assert calls == []


@pytest.mark.parametrize("artist", ["", "   ", "../../1/user/x?", f"{ARTIST}/../x"])
async def test_similares_con_mbid_invalido_no_hace_ninguna_peticion(artist: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _json([])

    with pytest.raises(ValueError, match="MBID debe ser un UUID"):
        await _adapter(handler).similar_artists(artist)
    assert calls == []


async def test_top_con_filas_pero_ninguna_valida_es_malformed() -> None:
    result = await _adapter(lambda request: _json([{"a": 1}])).top_recordings(ARTIST, token=TOKEN, limit=10)
    assert result.status is ListenBrainzStatus.MALFORMED


async def test_top_que_no_es_una_lista_es_malformed() -> None:
    result = await _adapter(lambda request: _json({"payload": []})).top_recordings(ARTIST, token=TOKEN, limit=10)
    assert result.status is ListenBrainzStatus.MALFORMED


async def test_top_cuerpo_sobre_el_tope_alto_es_too_large() -> None:
    big = httpx.Response(200, content=b"[" + b" " * TOP_RECORDINGS_MAX_BODY_BYTES + b"]")
    result = await _adapter(lambda request: big).top_recordings(ARTIST, token=TOKEN, limit=10)
    assert result.status is ListenBrainzStatus.TOO_LARGE


@pytest.mark.parametrize("status", [401, 403])
async def test_top_401_y_403_son_token_rejected(status: int) -> None:
    result = await _adapter(lambda request: httpx.Response(status)).top_recordings(ARTIST, token=TOKEN, limit=10)
    assert result.status is ListenBrainzStatus.TOKEN_REJECTED


async def test_top_404_y_lista_vacia_son_not_found() -> None:
    adapter404 = _adapter(lambda request: httpx.Response(404))
    assert (await adapter404.top_recordings(ARTIST, token=TOKEN, limit=10)).status is ListenBrainzStatus.NOT_FOUND
    adapter_empty = _adapter(lambda request: _json([]))
    assert (await adapter_empty.top_recordings(ARTIST, token=TOKEN, limit=10)).status is ListenBrainzStatus.NOT_FOUND


async def test_top_limit_menor_que_uno_es_un_error_de_programacion() -> None:
    with pytest.raises(ValueError, match="limit"):
        await _adapter(lambda request: _json([])).top_recordings(ARTIST, token=TOKEN, limit=0)


# --- estados comunes -----------------------------------------------------------------------------


async def test_429_con_retry_after_es_rate_limited_y_aplaza_la_siguiente_peticion() -> None:
    clock = _Clock()
    responses = iter([httpx.Response(429, headers={"Retry-After": "30"}), _json([_neighbour("a", "A", 1)])])
    adapter = _adapter(lambda request: next(responses), clock)
    first = await adapter.similar_artists(ARTIST)
    assert first.status is ListenBrainzStatus.RATE_LIMITED
    assert first.retry_after_seconds == 30.0
    second = await adapter.similar_artists(ARTIST)
    assert second.status is ListenBrainzStatus.OK
    assert clock.sleeps == [30.0]


async def test_429_con_retry_after_absurdo_se_acota() -> None:
    result = await _adapter(
        lambda request: httpx.Response(429, headers={"Retry-After": "999999"})
    ).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.RATE_LIMITED
    assert result.retry_after_seconds is not None and result.retry_after_seconds <= 120.0


async def test_429_sin_retry_after_no_inventa_espera() -> None:
    result = await _adapter(lambda request: httpx.Response(429)).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.RATE_LIMITED
    assert result.retry_after_seconds is None


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_5xx_es_unavailable(status: int) -> None:
    result = await _adapter(lambda request: httpx.Response(status)).similar_artists(ARTIST)
    assert result.status is ListenBrainzStatus.UNAVAILABLE


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t"), httpx.ConnectError("c"), TimeoutError()],
)
async def test_red_y_timeout_son_unavailable_sin_lanzar(error: Exception) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    similar = await _adapter(handler).similar_artists(ARTIST)
    top = await _adapter(handler).top_recordings(ARTIST, token=TOKEN, limit=5)
    assert similar.status is ListenBrainzStatus.UNAVAILABLE
    assert top.status is ListenBrainzStatus.UNAVAILABLE


async def test_cada_peticion_espera_su_turno_en_el_limitador() -> None:
    clock = _Clock()
    adapter = _adapter(lambda request: _json([_neighbour("a", "A", 1)]), clock)
    await adapter.similar_artists(ARTIST)
    await adapter.similar_artists(ARTIST)
    assert clock.sleeps == [1.0]


# --- el token nunca sale -----------------------------------------------------------------------------


async def test_el_token_no_aparece_en_resultados_ni_en_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    outcomes = []
    for handler in (
        lambda request: _json([_recording(1)]),
        lambda request: httpx.Response(401, text=f"bad Token {TOKEN}"),
        lambda request: httpx.Response(429, headers={"Retry-After": "5"}),
        lambda request: httpx.Response(500),
        lambda request: httpx.Response(200, content=b"{rota"),
        lambda request: _json({"x": 1}),
    ):
        outcomes.append(await _adapter(handler).top_recordings(ARTIST, token=TOKEN, limit=5))

    def raise_network_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"fallo con Authorization: Token {TOKEN}")

    outcomes.append(await _adapter(raise_network_error).top_recordings(ARTIST, token=TOKEN, limit=5))
    adapter = _adapter(lambda request: _json([_recording(1)]))
    assert TOKEN not in repr(adapter) and TOKEN not in str(vars(adapter))
    for outcome in outcomes:
        assert TOKEN not in repr(outcome)
        assert TOKEN not in str(outcome)
    assert TOKEN not in caplog.text
    assert "Token " not in caplog.text
