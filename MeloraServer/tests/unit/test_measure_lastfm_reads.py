"""Guion de lecturas de Last.fm (M23): no filtra secretos, sólo GET, límites y formas. Sin red."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import httpx

_SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "measure_lastfm_reads.py"
_spec = importlib.util.spec_from_file_location("measure_lastfm_reads", _SCRIPT)
reads = importlib.util.module_from_spec(_spec)
sys.modules["measure_lastfm_reads"] = reads
_spec.loader.exec_module(reads)

API_KEY = "FAKEKEY0123456789"
USER = "fake_usuario_secreto"
ENV = {"MELORA_LASTFM_API_KEY": API_KEY}
ERROR_MESSAGE = "mensaje-que-no-debe-salir"


class Run:
    def __init__(self, handler, argv, *, env=ENV, clock=None) -> None:
        self.requests: list[httpx.Request] = []
        self.lines: list[str] = []
        self.sleeps: list[float] = []

        def recording(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        client = httpx.Client(transport=httpx.MockTransport(recording))
        kwargs = {"clock": clock} if clock else {}
        self.code = reads.main(
            argv, http_client=client, env=env, out=self.lines.append, sleep=self.sleeps.append, **kwargs
        )

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _ok(payload: dict) -> httpx.Response:
    return httpx.Response(200, json=payload)


def test_key_and_user_never_printed_even_when_server_echoes_them() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = {"error": 6, "message": f"{ERROR_MESSAGE} {API_KEY} {USER} {request.url}"}
        return httpx.Response(500, json=body)

    run = Run(handler, ["--usuario", USER])
    assert run.requests
    for secret in (API_KEY, USER, ERROR_MESSAGE, "audioscrobbler", "api_key"):
        assert secret not in run.text
    assert "HTTP 500 error=6" in run.text


def test_network_failure_prints_only_the_exception_type() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"boom {API_KEY} {USER}", request=request)

    run = Run(handler, ["--usuario", USER, "--pasos", "R2,R6"])
    assert "ConnectError" in run.text
    assert API_KEY not in run.text and USER not in run.text
    assert run.code == 0  # un fallo no aborta el resto


def test_only_get_to_expected_host_without_session_or_signature() -> None:
    run = Run(lambda r: _ok({}), ["--usuario", USER, "--pasos", "R1,R2,R3,R4,R5,R6,R7"])
    assert len(run.requests) > 30
    for request in run.requests:
        assert request.method == "GET"
        assert request.url.host == "ws.audioscrobbler.com"
        assert request.url.path == "/2.0/"
        assert "sk" not in request.url.params and "api_sig" not in request.url.params
        assert request.url.params["format"] == "json"
        assert request.url.params["api_key"] == API_KEY


def test_missing_key_exits_nonzero_without_requests() -> None:
    run = Run(lambda r: _ok({}), [], env={})
    assert run.code != 0
    assert run.requests == []


def test_total_limit_cuts_and_failure_does_not_abort() -> None:
    now = [0.0]

    def clock() -> float:
        now[0] += 10.0
        return now[0]

    run = Run(lambda r: _ok({}), ["--pasos", "R1", "--limite-total-segundos", "45"], clock=clock)
    assert run.code == 3
    assert "límite total" in run.text
    assert 0 < len(run.requests) < 16


def test_request_failure_continues_with_next_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["artist"] == "AC/DC":
            return httpx.Response(503, text="no json")
        return _ok({"similarartists": {"artist": [], "@attr": {"artist": "x"}}})

    run = Run(handler, ["--pasos", "R2"])
    assert run.code == 0
    assert len(run.requests) == 8
    assert "HTTP 503" in run.text


def test_requests_are_paced_to_one_per_second() -> None:
    run = Run(lambda r: _ok({}), ["--pasos", "R5"])
    assert len(run.requests) == 2
    assert run.sleeps  # la segunda petición espera


def test_empty_similartracks_with_http_200() -> None:
    payload = {"similartracks": {"track": [], "@attr": {"artist": "AC/DC", "track": "Back in Black"}}}
    run = Run(lambda r: _ok(payload), ["--pasos", "R1"])
    assert "HTTP 200 error=- n=0 match=n/a mbid=n/a" in run.text
    assert "vacíos por grupo: 70-80=4, 90-2000=4, 2010=4, 2020-2026=4" in run.text


def test_counts_and_percentages_from_literal_api_shapes() -> None:
    payload = {
        "similartracks": {
            "track": [
                {"name": "a", "match": "1", "mbid": "abc"},
                {"name": "b", "match": "0.25", "mbid": ""},
                {"name": "c", "match": 0.5},
                {"name": "d", "match": "0.75", "mbid": "def"},
            ],
            "@attr": {"artist": "x"},
        }
    }
    run = Run(lambda r: _ok(payload), ["--pasos", "R1"])
    assert "n=4 match=0.25..1 mbid=50%" in run.text


def test_single_element_as_object_not_list() -> None:
    payload = {"similarartists": {"artist": {"name": "x", "match": "0.4", "mbid": "m", "image": [{"#text": "http://i"}]}}}
    run = Run(lambda r: _ok(payload), ["--pasos", "R2"])
    assert "n=1 match=0.4..0.4 mbid=100% image_con_url=1/1" in run.text


def test_toptracks_total_and_page() -> None:
    payload = {"toptracks": {"track": [{"name": "t", "mbid": ""}], "@attr": {"total": "4321"}}}
    run = Run(lambda r: _ok(payload), ["--pasos", "R3"])
    assert "limit=2000: HTTP 200 error=- n=1 total=4321 mbid=0%" in run.text
    assert "limit=50 page=50" in run.text
    assert run.requests[-1].url.params["page"] == "50"


def test_user_reads_print_shapes_but_never_names() -> None:
    payload = {
        "toptracks": {
            "track": [{"name": "Nombre-Privado", "artist": {"name": "Artista-Privado"}, "mbid": "m", "playcount": "3"}],
            "@attr": {"total": "7", "user": USER},
        },
        "user": {"name": USER, "playcount": "10", "url": "http://x"},
    }
    run = Run(lambda r: _ok(payload), ["--pasos", "R6", "--usuario", USER])
    assert "claves=name,artist,mbid,playcount" in run.text
    assert "total=7" in run.text
    assert "user.getInfo [-]: HTTP 200 error=- claves=name,playcount,url" in run.text
    for private in ("Nombre-Privado", "Artista-Privado", USER):
        assert private not in run.text


def test_r6_without_user_is_skipped_and_solo_privado_requires_it() -> None:
    run = Run(lambda r: _ok({}), ["--pasos", "R6"])
    assert "saltado" in run.text and run.requests == []
    run = Run(lambda r: _ok({}), ["--solo-privado"])
    assert run.code == 2 and run.requests == []


def test_solo_privado_runs_only_user_methods() -> None:
    run = Run(lambda r: httpx.Response(403, json={"error": 17}), ["--solo-privado", "--usuario", USER])
    assert {r.url.params["method"] for r in run.requests} <= {
        "user.getTopArtists", "user.getTopTracks", "user.getRecentTracks",
        "user.getLovedTracks", "user.getTopTags", "user.getInfo",
    }
    assert "HTTP 403 error=17" in run.text


def test_headers_names_and_selected_values_only() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={}, headers={"Cache-Control": "max-age=60", "X-Other": "secreto-valor"})

    run = Run(handler, ["--pasos", "R7"])
    assert "x-other" in run.text and "secreto-valor" not in run.text
    assert "'max-age=60'" in run.text


# ---- R8 ----

LEAK = "VALOR-SECRETO-XYZ"


def _r8_body(request: httpx.Request) -> dict:
    method = request.url.params.get("method") or ""
    if method == "user.getRecentTracks":
        track = {
            "name": LEAK, "mbid": LEAK, "streamable": "0", "url": LEAK,
            "artist": {"#text": LEAK, "mbid": LEAK},
            "album": {"#text": LEAK, "mbid": ""},
            "date": {"uts": "1700000000", "#text": LEAK},
            "image": [{"#text": LEAK, "size": "small"}, {"#text": LEAK, "size": "large"}, {"#text": "", "size": "x"}],
            "@attr": {"nowplaying": "true"},
        }
        return {"recenttracks": {"track": [track], "@attr": {"user": LEAK, "page": "1", "perPage": "5", "totalPages": "9", "total": "42"}}}
    if method == "artist.getSimilar":
        attr_artist = "Led Zeppelin" if request.url.params.get("autocorrect") == "1" else "led zepelin"
        return {"similarartists": {"artist": [{"name": LEAK, "match": "0.5", "playcount": 7}], "@attr": {"artist": attr_artist}}}
    if method == "artist.getTopTags":
        return {"toptags": {"tag": {"name": LEAK, "count": 100}, "@attr": {"artist": "Led Zeppelin"}}}
    return {"lovedtracks": {"track": [{"name": LEAK}], "@attr": {"user": LEAK, "total": "3"}}}


def _r8(handler=None) -> Run:
    return Run(handler or (lambda r: _ok(_r8_body(r))), ["--pasos", "R8", "--usuario", USER])


def test_r8_shape_tree_never_prints_values() -> None:
    run = _r8()
    for forbidden in (LEAK, USER, API_KEY, "1700000000", "audioscrobbler", "api_key", "0.5"):
        assert forbidden not in run.text
    assert "track: list[1]" in run.text
    assert "date: dict" in run.text and "uts: str(numérica)" in run.text
    assert "#text: str" in run.text and "nowplaying: str" in run.text
    assert "playcount: int" in run.text
    assert "total: str(numérica) = 42" in run.text and "page: str(numérica) = 1" in run.text
    assert "user: str" in run.text  # la clave sí, el valor no


def test_r8_from_autocorrect_loose_object_and_post() -> None:
    run = _r8()
    assert "n=1 total=42 nowplaying_en_primero=True" in run.text
    assert "artist.getSimilar autocorrect=1: HTTP 200 error=- n=1 attr.artist_difiere=True attr.artist=Led Zeppelin" in run.text
    assert "artist.getSimilar autocorrect=0: HTTP 200 error=- n=1 attr.artist_difiere=False attr.artist=led zepelin" in run.text
    assert "artist.getTopTags: HTTP 200 error=- elemento=dict" in run.text
    assert "user.getLovedTracks: HTTP 200 error=- elemento=list" in run.text
    assert "POST HTTP 200 error=- n=1" in run.text
    recent_from = [r for r in run.requests if "from" in r.url.params]
    assert len(recent_from) == 1 and recent_from[0].url.params["limit"] == "200"
    assert run.sleeps


def test_r8_allows_exactly_one_unsigned_post_in_the_body() -> None:
    run = _r8()
    posts = [r for r in run.requests if r.method == "POST"]
    assert len(posts) == 1
    body = posts[0].content.decode()
    assert "method=artist.getSimilar" in body and "limit=5" in body and "format=json" in body
    assert "api_sig" not in body and "sk=" not in body
    assert posts[0].url.query == b""  # nada en la URL
    for request in run.requests:
        assert request.method in ("GET", "POST")
        assert "sk" not in request.url.params and "api_sig" not in request.url.params


def test_r8_requires_user_and_post_guard() -> None:
    run = Run(lambda r: _ok({}), ["--pasos", "R8"])
    assert "R8 saltado" in run.text and run.requests == []
    reader = reads.Reader(
        httpx.Client(transport=httpx.MockTransport(lambda r: _ok({}))), API_KEY,
        out=lambda s: None, sleep=lambda s: None, clock=lambda: 0.0, total_limit=10,
    )
    for method, params in (("user.getInfo", {}), ("artist.getSimilar", {"sk": "x"}), ("artist.getSimilar", {"api_sig": "x"})):
        try:
            reader.post_unsigned(method, **params)
        except ValueError:
            continue
        raise AssertionError("POST permitido indebidamente")


def test_r8_error_message_not_printed() -> None:
    run = _r8(lambda r: httpx.Response(500, json={"error": 6, "message": f"{ERROR_MESSAGE} {USER}"}))
    assert ERROR_MESSAGE not in run.text and USER not in run.text
    assert "HTTP 500 error=6" in run.text
