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
    run = Run(lambda r: _ok({}), ["--usuario", USER])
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
