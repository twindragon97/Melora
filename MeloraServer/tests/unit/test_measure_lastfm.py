"""Guion de mediciones de Last.fm (M22 A-2): formas, paradas, avisos y que no imprime secretos. Sin red."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from melora.providers.lastfm_client import sign_params

_SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "measure_lastfm.py"
_spec = importlib.util.spec_from_file_location("measure_lastfm", _SCRIPT)
measure = importlib.util.module_from_spec(_spec)
sys.modules["measure_lastfm"] = measure  # los dataclasses del guion lo buscan ahí
_spec.loader.exec_module(measure)

API_KEY = "FAKEKEY0123456789"
SECRET = "FAKESECRET9876543210"
SESSION_KEY = "FAKESK-abcdef123456"
TOKEN = "FAKETOKEN-xyz789000"
ENV = {"MELORA_LASTFM_API_KEY": API_KEY, "MELORA_LASTFM_SHARED_SECRET": SECRET}
AUTH_LINE = "URL de autorización:"

ARTIST = measure.TEST_ARTIST
FILTERED = {
    "scrobbles": {
        "scrobble": {
            "artist": {"corrected": "0", "#text": "Unknown Artist"},
            "track": {"corrected": "0", "#text": "Canción de prueba 0"},
            "ignoredMessage": {"code": "1", "#text": "Artist ignored"},
            "timestamp": "1",
        },
        "@attr": {"accepted": "0", "ignored": "1"},
    }
}
ACCEPTED_ONE = {
    "scrobbles": {
        "scrobble": {
            "track": {"corrected": "0", "#text": "Canción de prueba 1"},
            "ignoredMessage": {"code": "0", "#text": ""},
            "timestamp": "2",
        },
        "@attr": {"accepted": 1, "ignored": 0},
    }
}


def _json(payload: dict) -> httpx.Response:
    return httpx.Response(200, json=payload, headers={"Retry-After": "7"})


class Fake:
    """Transporte falso: registra peticiones y responde por método."""

    def __init__(self, overrides: dict[str, Callable[[dict], httpx.Response]] | None = None) -> None:
        self.requests: list[dict[str, str]] = []
        self.overrides = overrides or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        params = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.requests.append(params)
        method = params["method"]
        if params.get("api_sig") not in (None, "0" * 32):
            unsigned = {k: v for k, v in params.items() if k != "api_sig"}
            assert params["api_sig"] == sign_params(unsigned, SECRET)
        if method in self.overrides:
            return self.overrides[method](params)
        if method == "auth.getToken":
            return _json({"token": TOKEN})
        if method == "auth.getSession":
            return _json({"session": {"name": "fakeuser", "key": SESSION_KEY, "subscriber": 0}})
        if method == "track.scrobble":
            return _json(FILTERED)
        if method in ("track.love", "track.unlove"):
            if "track" not in params:
                return _json({"error": 6, "message": f"Invalid parameters {API_KEY}"})
            if params["api_sig"] == "0" * 32:
                return _json({"error": 13, "message": "Invalid method signature"})
            return _json({})
        if method == "user.getLovedTracks":
            return _json({"lovedtracks": {"track": [{"name": "Canción de prueba 8", "date": {"uts": "5"}}]}})
        if method == "track.updateNowPlaying":
            return _json({"nowplaying": {"track": {"#text": "Canción de prueba 7"}}})
        raise AssertionError(method)

    def methods(self) -> list[str]:
        return [r["method"] for r in self.requests]


def run(argv: list[str], fake: Fake, sleeps: list[float] | None = None) -> tuple[int, list[str]]:
    lines: list[str] = []
    recorded = sleeps if sleeps is not None else []
    with httpx.Client(transport=httpx.MockTransport(fake)) as client:
        code = measure.main(
            argv,
            http_client=client,
            env=ENV,
            out=lines.append,
            sleep=recorded.append,
            clock=lambda: 1_800_000_000.0,
            arm_watchdog=False,
        )
    return code, lines


def test_never_prints_secrets() -> None:
    fake = Fake({"track.unlove": lambda p: _json({"error": 6, "message": f"bad {API_KEY} {SESSION_KEY}"})})
    code, lines = run(["--pasos", "M1,M2,M3", "--acepto-perfil-publico"], fake)
    assert code == 1  # M1 espera el 13 y el falso responde 6: para ahí
    sigs = [r["api_sig"] for r in fake.requests if "api_sig" in r]
    assert sigs
    shown = "\n".join(line for line in lines if not line.startswith(AUTH_LINE))
    for secret in (API_KEY, SECRET, SESSION_KEY, TOKEN, *sigs, "audioscrobbler", "api_key="):
        assert secret not in shown
    assert "message repite parámetros enviados: sí" in shown
    assert any(line.startswith(AUTH_LINE) and TOKEN in line for line in lines)


def test_full_happy_run_prints_no_secrets() -> None:
    xml = '<lfm status="ok"><scrobbles accepted="0" ignored="1"><scrobble><track>Canción de prueba 0</track></scrobble></scrobbles></lfm>'
    fake = Fake(
        {
            "track.scrobble": lambda p: _json(_scrobble_for(p))
            if "format" in p
            else httpx.Response(200, text=xml)
        }
    )
    code, lines = run(["--pasos", "M1,M2,M7,M6,M3,M4,M5,M8,M9,M10,M11", "--acepto-perfil-publico"], fake)
    shown = "\n".join(line for line in lines if not line.startswith(AUTH_LINE))
    assert code == 0, shown
    for secret in (API_KEY, SECRET, SESSION_KEY, *(r["api_sig"] for r in fake.requests if "api_sig" in r)):
        assert secret not in shown


def _scrobble_for(params: dict[str, str]) -> dict:
    artists = [v for k, v in params.items() if k.startswith("artist")]
    entries = [
        {
            "track": {"#text": params[k.replace("artist", "track")]},
            "timestamp": params[k.replace("artist", "timestamp")],
            "ignoredMessage": {"code": "1" if a == "Unknown Artist" else "0", "#text": ""},
        }
        for k, a in ((k, v) for k, v in params.items() if k.startswith("artist"))
    ]
    ignored = sum(a == "Unknown Artist" for a in artists)
    scrobble = entries[0] if len(entries) == 1 and "artist" in params else entries
    return {"scrobbles": {"scrobble": scrobble, "@attr": {"accepted": len(entries) - ignored, "ignored": ignored}}}


def test_shape_with_attr_and_object() -> None:
    fake = Fake({"track.scrobble": lambda p: _json(ACCEPTED_ONE)})
    code, lines = run(["--pasos", "M3", "--acepto-perfil-publico"], fake)
    text = "\n".join(lines)
    assert code == 0
    assert "@attr presente (accepted=1, ignored=0); scrobble en forma objeto" in text
    assert "Canción de prueba 1" in text
    assert "HTTP 200" in text and "retry-after" in text
    assert "7" not in "".join(l for l in lines if "retry-after" in l).replace("retry-after", "")


def test_shape_without_attr_and_array() -> None:
    body = {
        "scrobbles": {
            "scrobble": [
                {"track": {"#text": "Canción de prueba 3"}, "ignoredMessage": {"code": "0"}, "timestamp": "9"},
                {"track": {"#text": "Canción de prueba 4"}, "ignoredMessage": {"code": "1"}, "timestamp": "8"},
                {"track": {"#text": "Canción de prueba 5"}, "ignoredMessage": {"code": "0"}, "timestamp": "7"},
            ]
        }
    }
    fake = Fake({"track.scrobble": lambda p: _json(body)})
    code, lines = run(["--pasos", "M5", "--acepto-perfil-publico"], fake)
    text = "\n".join(lines)
    assert code == 0
    assert "@attr ausente; scrobble en forma array; entradas=3" in text
    assert "['Canción de prueba 3', 'Canción de prueba 4', 'Canción de prueba 5']" in text
    assert "suma lo enviado (3): sí" in text
    assert "scrobble: array(len=3)" in text


def test_xml_step_sends_no_format_and_prints_tags() -> None:
    xml = (
        '<lfm status="ok"><scrobbles accepted="0" ignored="1"><scrobble>'
        "<track corrected=\"0\">Canción de prueba 0</track><timestamp>1</timestamp>"
        '<ignoredMessage code="1">Artist ignored</ignoredMessage></scrobble></scrobbles></lfm>'
    )
    fake = Fake({"track.scrobble": lambda p: _json(FILTERED) if "format" in p else httpx.Response(200, text=xml)})
    code, lines = run(["--pasos", "M2,M7", "--acepto-perfil-publico"], fake)
    text = "\n".join(lines)
    assert code == 0
    assert "format" not in fake.requests[-1]
    assert "<lfm [status=ok]>" in text and "<scrobbles [accepted=0, ignored=1]>" in text
    assert "texto=str(len=" in text  # el texto de ignoredMessage no se imprime


def test_stops_on_first_unexpected_result() -> None:
    fake = Fake({"track.scrobble": lambda p: _json(ACCEPTED_ONE)})
    code, lines = run(["--pasos", "M2,M3,M4", "--acepto-perfil-publico"], fake)
    assert code == 1
    assert fake.methods().count("track.scrobble") == 1
    assert any("PARADO" in line and "M2" in line for line in lines)
    assert any("NO filtró" in line for line in lines)


def test_refuses_profile_writes_without_flag_and_makes_no_request() -> None:
    fake = Fake()
    code, lines = run(["--pasos", "M2,M3,M5,M6,M7"], fake)
    text = "\n".join(lines)
    assert code == 2
    assert fake.requests == []
    assert "ESCUCHA PERMANENTE" in text and "DOS ESCUCHAS PERMANENTES" in text
    for step in ("M2", "M6", "M7"):
        assert any(line.startswith(f"RECHAZADO: {step} ") for line in lines)
    assert "nada si Last.fm filtra" in text and "hasta 11" in text


@pytest.mark.parametrize("step", ["M2", "M6", "M7", "M8", "M9", "M12"])
def test_other_profile_writers_also_require_flag(step: str) -> None:
    fake = Fake()
    code, _ = run(["--pasos", f"M3,{step}"], fake)
    assert code == 2 and fake.requests == []


def test_m12_needs_m3_before_it() -> None:
    fake = Fake()
    code, lines = run(["--pasos", "M12", "--acepto-perfil-publico"], fake)
    assert code == 2 and fake.requests == []
    assert any("M3" in line for line in lines)


def test_m6_is_skipped_when_m2_did_not_run() -> None:
    fake = Fake()
    code, lines = run(["--pasos", "M6", "--acepto-perfil-publico"], fake)
    assert code == 0
    assert "track.scrobble" not in fake.methods()
    assert any("[M6] saltado" in line for line in lines)


def _ignored_with_code(code: str) -> dict:
    body = {"scrobbles": {"scrobble": dict(FILTERED["scrobbles"]["scrobble"]), "@attr": {"accepted": 0, "ignored": 1}}}
    body["scrobbles"]["scrobble"]["ignoredMessage"] = {"code": code, "#text": ""}
    return body


def test_m6_and_m7_are_skipped_when_m2_was_ignored_for_another_reason() -> None:
    fake = Fake({"track.scrobble": lambda p: _json(_ignored_with_code("3"))})
    code, lines = run(["--pasos", "M2,M6,M7", "--acepto-perfil-publico"], fake)
    assert code == 1  # M2 espera código 1 y para ahí
    fake = Fake({"track.scrobble": lambda p: _json(_ignored_with_code("3"))})
    measurer_lines: list[str] = []
    with httpx.Client(transport=httpx.MockTransport(fake)) as client:
        m = measure.Measurer(client, API_KEY, SECRET, out=measurer_lines.append, sleep=lambda s: None, clock=lambda: 1_800_000_000.0)
        assert m.open_session()
        measure.step_m2(m)
        assert m.m2_filtered is False
        assert measure.step_m6(m) and measure.step_m7(m)
    assert fake.methods().count("track.scrobble") == 1
    assert any("[M6] saltado" in l for l in measurer_lines) and any("[M7] saltado" in l for l in measurer_lines)


def test_m7_is_skipped_without_m2() -> None:
    fake = Fake()
    code, lines = run(["--pasos", "M7", "--acepto-perfil-publico"], fake)
    assert code == 0 and "track.scrobble" not in fake.methods()
    assert any("[M7] saltado" in line for line in lines)


def test_m6_runs_after_m2_filtered_and_sends_eleven() -> None:
    fake = Fake({"track.scrobble": lambda p: _json(_scrobble_for(p))})
    code, _ = run(["--pasos", "M2,M6", "--acepto-perfil-publico"], fake)
    batch = fake.requests[-1]
    assert code == 0
    assert "artist[10]" in batch and "albumArtist[0]" in batch and "album[0]" in batch
    assert "albumArtist[1]" not in batch
    timestamps = [v for k, v in batch.items() if k.startswith("timestamp")]
    assert len(set(timestamps)) == 11


def test_m14_must_run_alone() -> None:
    fake = Fake()
    code, lines = run(["--pasos", "M14,M1"], fake)
    assert code == 2 and fake.requests == []
    assert any("M14" in line and "solo" in line for line in lines)


def test_m14_waits_then_makes_exactly_one_call_and_prints_only_the_code() -> None:
    fake = Fake({"track.unlove": lambda p: _json({"error": 9, "message": f"x {SESSION_KEY}"})})
    sleeps: list[float] = []
    code, lines = run(["--pasos", "M14"], fake, sleeps)
    assert code == 0
    assert fake.methods().count("track.unlove") == 1
    assert fake.methods()[-1] == "track.unlove"
    assert sleeps == [120]
    shown = "\n".join(lines)
    assert "REVOCA AHORA" in shown and "last.fm/settings/applications" in shown
    assert "M14: HTTP 200; error 9" in shown
    assert SESSION_KEY not in "\n".join(line for line in lines if not line.startswith(AUTH_LINE))


def test_session_polls_through_error_14_then_succeeds() -> None:
    calls: list[int] = []

    def get_session(params: dict[str, str]) -> httpx.Response:
        calls.append(1)
        if len(calls) < 3:
            return _json({"error": 14, "message": "Unauthorized Token"})
        return _json({"session": {"name": "fakeuser", "key": SESSION_KEY}})

    sleeps: list[float] = []
    code, _ = run(["--pasos", "M10"], Fake({"auth.getSession": get_session}), sleeps)
    assert code == 0
    assert sleeps == [5, 5]


def test_session_gives_up_after_the_cap() -> None:
    fake = Fake({"auth.getSession": lambda p: _json({"error": 14, "message": "x"})})
    sleeps: list[float] = []
    code, lines = run(["--pasos", "M10"], fake, sleeps)
    assert code == 1
    assert fake.methods().count("auth.getSession") == measure.SESSION_POLL_ATTEMPTS
    assert any("tiempo agotado" in line for line in lines)


def test_missing_credentials_are_rejected_without_requests() -> None:
    fake = Fake()
    lines: list[str] = []
    with httpx.Client(transport=httpx.MockTransport(fake)) as client:
        code = measure.main(["--pasos", "M1"], http_client=client, env={}, out=lines.append, arm_watchdog=False)
    assert code == 2 and fake.requests == []


def _shown(lines: list[str]) -> str:
    return "\n".join(line for line in lines if not line.startswith(AUTH_LINE))


def test_ignored_message_text_is_masked_when_it_echoes_a_sent_value() -> None:
    body = _ignored_with_code("1")
    body["scrobbles"]["scrobble"]["ignoredMessage"]["#text"] = f"Artist ignored {ARTIST} {SESSION_KEY}"
    fake = Fake({"track.scrobble": lambda p: _json(body)})
    _, lines = run(["--pasos", "M2", "--acepto-perfil-publico"], fake)
    shown = _shown(lines)
    assert SESSION_KEY not in shown and "Artist ignored" not in shown
    ok_fake = Fake({"track.scrobble": lambda p: _json(FILTERED)})
    _, ok_lines = run(["--pasos", "M2", "--acepto-perfil-publico"], ok_fake)
    assert "Artist ignored" in _shown(ok_lines)  # sin eco se sigue viendo el texto


def test_unexpected_exception_prints_only_its_type_and_returns_1() -> None:
    body = {"scrobbles": {"scrobble": {"track": [f"{SESSION_KEY}"], "timestamp": "1"}}}
    fake = Fake({"track.scrobble": lambda p: _json(body)})
    code, lines = run(["--pasos", "M3", "--acepto-perfil-publico"], fake)
    assert code == 1
    assert any("TypeError" in line for line in lines)
    assert SESSION_KEY not in _shown(lines)


def test_watchdog_exits_even_if_printing_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    exits: list[int] = []
    monkeypatch.setattr(measure.os, "_exit", exits.append)

    def broken(_: str) -> None:
        raise OSError("stdout cerrado")

    with pytest.raises(OSError):
        measure._abort_on_deadline(broken)
    assert exits == [3]


@pytest.mark.parametrize("limit", ["0", "-5", "100000"])
def test_total_limit_is_range_checked(limit: str) -> None:
    fake = Fake()
    code, lines = run(["--pasos", "M1", "--limite-total-segundos", limit], fake)
    assert code == 2 and fake.requests == []
    assert any("--limite-total-segundos" in line for line in lines)


def test_duplicate_steps_are_rejected() -> None:
    fake = Fake()
    code, lines = run(["--pasos", "M1,M1"], fake)
    assert code == 2 and fake.requests == []
    assert any("repetidos" in line for line in lines)


def test_stop_after_first_love_says_the_heart_stays() -> None:
    fake = Fake({"user.getLovedTracks": lambda p: _json({"lovedtracks": {"track": []}})})
    code, lines = run(["--pasos", "M9", "--acepto-perfil-publico"], fake)
    assert code == 1
    assert any("PARADO" in line and "corazón" in line and "--pasos M11" in line for line in lines)


def test_timeout_in_a_write_step_says_it_may_have_arrived() -> None:
    def timeout(_: dict[str, str]) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout {SESSION_KEY}")

    code, lines = run(["--pasos", "M3", "--acepto-perfil-publico"], Fake({"track.scrobble": timeout}))
    shown = _shown(lines)
    assert code == 1
    assert "PUDO llegar" in shown and SESSION_KEY not in shown


def test_flag_prints_permanence_warning_at_start() -> None:
    _, lines = run(["--pasos", "M3", "--acepto-perfil-publico"], Fake({"track.scrobble": lambda p: _json(ACCEPTED_ONE)}))
    assert any(line.startswith("AVISO DE PERMANENCIA: M3") for line in lines)


def test_authorization_line_warns_not_to_paste_it() -> None:
    _, lines = run(["--pasos", "M10"], Fake())
    assert any("NO pegues esta línea" in line and "sesión obtenida" in line for line in lines)


def test_http_error_with_url_and_secret_is_not_printed() -> None:
    def boom(_: dict[str, str]) -> httpx.Response:
        raise httpx.ConnectError(f"https://ws.audioscrobbler.com/2.0/?api_key={API_KEY} {SESSION_KEY}")

    _, lines = run(["--pasos", "M1"], Fake({"track.unlove": boom}))
    shown = _shown(lines)
    assert "ConnectError" in shown
    for leaked in (API_KEY, SESSION_KEY, "audioscrobbler", "https://"):
        assert leaked not in shown


def test_xml_error_with_secrets_is_not_printed() -> None:
    xml = f'<lfm status="failed"><error code="6">bad {API_KEY} {SESSION_KEY}</error></lfm>'
    fake = Fake({"track.scrobble": lambda p: _json(FILTERED) if "format" in p else httpx.Response(200, text=xml)})
    code, lines = run(["--pasos", "M2,M7", "--acepto-perfil-publico"], fake)
    shown = _shown(lines)
    assert code == 1
    assert API_KEY not in shown and SESSION_KEY not in shown
    assert "código 6" in shown and "message repite parámetros enviados: sí" in shown


def test_m1_never_calls_track_love() -> None:
    fake = Fake()
    code, _ = run(["--pasos", "M1"], fake)
    assert code == 0
    assert "track.love" not in fake.methods()
    assert fake.methods().count("track.unlove") == 2


def _lowercase_filtered() -> dict:
    return {
        "scrobbles": {
            "scrobble": {
                "track": {"#text": "Canción de prueba 0"},
                "ignoredmessage": {"code": "1", "#text": "Artist name failed filter: Unknown Artist"},
                "timestamp": "1",
            },
            "@attr": {"accepted": 0, "ignored": 1},
        }
    }


def test_lowercase_ignoredmessage_is_read_in_json_and_spelling_is_printed() -> None:
    fake = Fake({"track.scrobble": lambda p: _json(_lowercase_filtered())})
    code, lines = run(["--pasos", "M2", "--acepto-perfil-publico"], fake)
    shown = _shown(lines)
    assert code == 0, shown
    assert "grafía de ignoredMessage recibida: ['ignoredmessage']" in shown
    assert "no se pudo leer" not in shown


def test_lowercase_ignoredmessage_is_read_in_xml() -> None:
    xml = (
        '<lfm status="ok"><scrobbles accepted="0" ignored="1"><scrobble><track>Canción de prueba 0</track>'
        '<ignoredmessage code="1">x</ignoredmessage></scrobble></scrobbles></lfm>'
    )
    fake = Fake({"track.scrobble": lambda p: _json(FILTERED) if "format" in p else httpx.Response(200, text=xml)})
    code, lines = run(["--pasos", "M2,M7", "--acepto-perfil-publico"], fake)
    shown = _shown(lines)
    assert code == 0, shown
    assert "grafía de ignoredMessage recibida: ['ignoredmessage']" in shown


def test_missing_ignored_message_says_it_could_not_be_read() -> None:
    body = {"scrobbles": {"scrobble": {"track": {"#text": "Canción de prueba 0"}, "timestamp": "1"}, "@attr": {"accepted": 0, "ignored": 1}}}
    fake = Fake({"track.scrobble": lambda p: _json(body)})
    _, lines = run(["--pasos", "M2", "--acepto-perfil-publico"], fake)
    shown = _shown(lines)
    assert "no se pudo leer el motivo" in shown
    assert "grafía de ignoredMessage recibida: ninguna" in shown


def test_official_filter_text_with_unknown_artist_is_not_masked() -> None:
    fake = Fake({"track.scrobble": lambda p: _json(_lowercase_filtered())})
    _, lines = run(["--pasos", "M2", "--acepto-perfil-publico"], fake)
    assert "Artist name failed filter: Unknown Artist" in _shown(lines)


@pytest.mark.parametrize("error", [httpx.ReadError("x"), httpx.RemoteProtocolError("x")])
def test_read_and_protocol_errors_in_a_write_step_also_say_it_may_have_arrived(error: Exception) -> None:
    def fail(_: dict[str, str]) -> httpx.Response:
        raise error

    _, lines = run(["--pasos", "M3", "--acepto-perfil-publico"], Fake({"track.scrobble": fail}))
    assert "PUDO llegar" in _shown(lines)


def test_unexpected_exception_after_a_love_says_the_heart_stays() -> None:
    def broken(_: dict[str, str]) -> httpx.Response:
        raise RuntimeError("x")

    _, lines = run(["--pasos", "M9", "--acepto-perfil-publico"], Fake({"user.getLovedTracks": broken}))
    assert any("ERROR" in line and "corazón" in line and "--pasos M11" in line for line in lines)


def test_watchdog_mentions_the_heart_when_there_is_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(measure.os, "_exit", lambda code: None)
    lines: list[str] = []
    measure._abort_on_deadline(lines.append, lambda: True)
    assert any("corazón" in line and "--pasos M11" in line for line in lines)


def test_reply_repr_does_not_show_sent_values() -> None:
    reply = measure.Reply(200, [], None, None, None, False, [SESSION_KEY])
    assert SESSION_KEY not in repr(reply)


def test_api_url_is_https() -> None:
    assert measure.API_URL.startswith("https://")
