"""Métodos de escritura del cliente de Last.fm.

Sin red de Last.fm: `httpx.MockTransport`. Los *fixtures* están reconstruidos de lo medido.
"""

from __future__ import annotations

import hashlib
import logging
import socket
import threading
from collections.abc import Callable
from urllib.parse import parse_qs

import httpx
import pytest

from melora.platform.config import LastFmCredentials
from melora.providers.lastfm_client import (
    WRITE_TIMEOUT,
    Delivery,
    LastFmClient,
    LastFmError,
    LastFmErrorKind,
    ScrobbleEntry,
    ScrobbleStatus,
    parse_scrobble_response,
    sign_params,
)

API_KEY = "KEY-0123456789abcdef"
SECRET = "SECRET-fedcba9876543210"
SESSION_KEY = "SK-zzzzyyyyxxxx"
CREDENTIALS = LastFmCredentials(api_key=API_KEY, shared_secret=SECRET)

Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler) -> tuple[LastFmClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = httpx.Client(transport=httpx.MockTransport(record), follow_redirects=False)
    return LastFmClient(CREDENTIALS, http), seen


def _json(body: object, status: int = 200) -> Handler:
    return lambda request: httpx.Response(status, json=body)


def _raising(error: Exception) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    return handler


def _query(request: httpx.Request) -> dict[str, str]:
    return {key: value[0] for key, value in parse_qs(request.content.decode()).items()}


def _ok_entry(timestamp: str, code: str = "0", track: str = "Canción de prueba") -> dict[str, object]:
    return {
        "artist": {"corrected": "0", "#text": "Melora Prueba Ñandú"},
        "album": {"corrected": "0"},
        "track": {"corrected": "0", "#text": track},
        "ignoredMessage": {"code": code, "#text": ""},
        "albumArtist": {"corrected": "0", "#text": ""},
        "timestamp": timestamp,
    }


def _body(entries: object, accepted: object, ignored: object) -> dict[str, object]:
    return {"scrobbles": {"@attr": {"accepted": accepted, "ignored": ignored}, "scrobble": entries}}


# Una pista filtrada, `scrobble` es un objeto.
FIXTURE_M2 = {
    "scrobbles": {
        "@attr": {"ignored": 1, "accepted": 0},
        "scrobble": {
            "artist": {"corrected": "0", "#text": "Unknown Artist"},
            "album": {"corrected": "0"},
            "track": {"corrected": "0", "#text": "Canción de prueba 0"},
            "ignoredMessage": {"code": "1", "#text": ""},
            "albumArtist": {"corrected": "0", "#text": ""},
            "timestamp": "1761800000",
        },
    }
}

# Enviadas 3, 4, 5; devueltas 3, 5, 4 (las aceptadas primero).
FIXTURE_M5 = {
    "scrobbles": {
        "@attr": {"ignored": 1, "accepted": 2},
        "scrobble": [
            _ok_entry("1761800003", "0", "Canción de prueba 3"),
            _ok_entry("1761800005", "0", "Canción de prueba 5"),
            _ok_entry("1761800004", "1", "Canción de prueba 4"),
        ],
    }
}
SENT_M5 = ["1761800003", "1761800004", "1761800005"]


# ---------------------------------------------------------------- U-F: firma


def test_firma_con_indices_de_dos_cifras_no_ascii_y_orden_ascii() -> None:
    # Orden ASCII escrito a mano: `albumArtist[0]` < `api_key` < `artist[10]` < `artist[2]` <
    # `method` < `sk` < `trackNumber[0]` ('N' < '[') < `track[0]`. Sin `format`.
    params = {
        "track[0]": "Canción ñandú",
        "artist[2]": "B",
        "sk": "SESSION",
        "method": "track.scrobble",
        "trackNumber[0]": "3",
        "artist[10]": "A",
        "api_key": "KEY",
        "albumArtist[0]": "Ñ",
        "format": "json",
    }
    payload = (
        "albumArtist[0]Ñ" "api_keyKEY" "artist[10]A" "artist[2]B" "methodtrack.scrobble"
        "skSESSION" "trackNumber[0]3" "track[0]Canción ñandú" "SECRET"
    )
    assert sign_params(params, "SECRET") == hashlib.md5(payload.encode("utf-8")).hexdigest()  # noqa: S324


def test_la_firma_incluye_la_sk_y_va_en_el_cuerpo() -> None:
    client, seen = _client(_json({}))
    client.love(SESSION_KEY, "Artista", "Pista")
    sent = _query(seen[0])
    assert sent["sk"] == SESSION_KEY and sent["format"] == "json"
    unsigned = {key: value for key, value in sent.items() if key not in {"api_sig", "format"}}
    assert sent["api_sig"] == sign_params(unsigned, SECRET)


def test_la_sk_no_sale_por_repr_excepcion_ni_logs(caplog: pytest.LogCaptureFixture) -> None:
    client, seen = _client(_json({"error": 6, "message": "Invalid parameters"}, 400))
    with caplog.at_level(logging.DEBUG), pytest.raises(LastFmError) as caught:
        client.love(SESSION_KEY, "Artista", "Pista")
    api_sig = _query(seen[0])["api_sig"]
    output = caplog.text + str(caught.value) + repr(caught.value) + repr(client)
    for secret in (SESSION_KEY, api_sig, SECRET, API_KEY):
        assert secret not in output
    assert "error_code=6" in caplog.text


def test_el_message_que_repite_un_parametro_enviado_no_se_registra(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, _ = _client(_json({"error": 6, "message": "Invalid artist: Artista Secreto"}, 400))
    with caplog.at_level(logging.DEBUG), pytest.raises(LastFmError):
        client.love(SESSION_KEY, "Artista Secreto", "Pista")
    assert "Artista Secreto" not in caplog.text
    assert "error_code=6" in caplog.text


def test_el_message_ajeno_se_registra_truncado(caplog: pytest.LogCaptureFixture) -> None:
    client, _ = _client(_json({"error": 6, "message": "Q" * 500}, 400))
    with caplog.at_level(logging.DEBUG), pytest.raises(LastFmError):
        client.love(SESSION_KEY, "Artista", "Pista")
    assert "Q" * 200 in caplog.text and "Q" * 201 not in caplog.text


# ---------------------------------------------------------------- envío


def test_scrobble_envia_indices_y_no_envia_chosenbyuser_ni_albumartist() -> None:
    client, seen = _client(_json(FIXTURE_M5))
    entries = [
        ScrobbleEntry("A", "T3", 1761800003, album="Alb", duration_seconds=200),
        ScrobbleEntry("B", "T4", 1761800004),
    ]
    client.scrobble(SESSION_KEY, entries)
    sent = _query(seen[0])
    assert sent["method"] == "track.scrobble"
    assert sent["artist[0]"] == "A" and sent["album[0]"] == "Alb" and sent["duration[0]"] == "200"
    assert sent["timestamp[1]"] == "1761800004" and "album[1]" not in sent
    assert not any(key.startswith(("chosenByUser", "albumArtist")) for key in sent)
    timeout = seen[0].extensions["timeout"]
    assert timeout["read"] == WRITE_TIMEOUT.read == 15.0


def test_love_unlove_y_now_playing_no_envian_autocorrect_y_aceptan_vacio() -> None:
    client, seen = _client(_json({}))
    client.love(SESSION_KEY, "A", "T")
    client.unlove(SESSION_KEY, "A", "T")
    client.update_now_playing(SESSION_KEY, "A", "T", album="Alb")
    assert [_query(request)["method"] for request in seen] == [
        "track.love",
        "track.unlove",
        "track.updateNowPlaying",
    ]
    assert all("autocorrect" not in _query(request) for request in seen)


def test_now_playing_m8_es_exito_sin_analizar() -> None:
    body = {"nowplaying": {"artist": {"corrected": "0", "#text": "X"}, "ignoredMessage": {"code": "0"}}}
    client, _ = _client(_json(body))
    client.update_now_playing(SESSION_KEY, "A", "T")


def test_un_200_con_error_no_es_exito() -> None:
    client, _ = _client(_json({"error": 9, "message": "Invalid session key"}))
    with pytest.raises(LastFmError) as caught:
        client.love(SESSION_KEY, "A", "T")
    assert caught.value.kind is LastFmErrorKind.TOKEN_INVALID and caught.value.error_code == 9


# ---------------------------------------------------------------- U-T: entrega


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectError("x"), httpx.ConnectTimeout("x"), httpx.PoolTimeout("x")],
)
def test_fallos_de_conexion_son_not_sent(error: Exception) -> None:
    client, _ = _client(_raising(error))
    with pytest.raises(LastFmError) as caught:
        client.scrobble(SESSION_KEY, [ScrobbleEntry("A", "T", 1)])
    assert caught.value.delivery is Delivery.NOT_SENT
    assert caught.value.kind is LastFmErrorKind.UNAVAILABLE


@pytest.mark.parametrize(
    "error",
    [
        httpx.ReadTimeout("x"),
        httpx.WriteTimeout("x"),
        httpx.WriteError("x"),
        httpx.ReadError("x"),
        httpx.RemoteProtocolError("x"),
        RuntimeError("clase no prevista"),
    ],
)
def test_el_resto_de_fallos_pudieron_llegar(error: Exception) -> None:
    client, _ = _client(_raising(error))
    with pytest.raises(LastFmError) as caught:
        client.scrobble(SESSION_KEY, [ScrobbleEntry("A", "T", 1)])
    assert caught.value.delivery is Delivery.MAYBE_DELIVERED


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"<html>no es json"),
        httpx.Response(200, json=["no", "es", "objeto"]),
        httpx.Response(500, content=b"boom"),
        httpx.Response(503, json={"nada": 1}),
        httpx.Response(302, headers={"Location": "https://otro.example/"}),
    ],
)
def test_respuestas_ilegibles_o_5xx_o_3xx_pudieron_llegar(response: httpx.Response) -> None:
    client, _ = _client(lambda request: response)
    with pytest.raises(LastFmError) as caught:
        client.scrobble(SESSION_KEY, [ScrobbleEntry("A", "T", 1)])
    assert caught.value.delivery is Delivery.MAYBE_DELIVERED


def test_plazo_agotado_al_leer_pudo_llegar(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.providers import lastfm_client

    monkeypatch.setattr(lastfm_client, "WRITE_TOTAL_DEADLINE_SECONDS", -1.0)
    client, _ = _client(_json(FIXTURE_M2))
    with pytest.raises(LastFmError) as caught:
        client.scrobble(SESSION_KEY, [ScrobbleEntry("A", "T", 1761800000)])
    assert caught.value.delivery is Delivery.MAYBE_DELIVERED


def test_un_fallo_de_tls_real_llega_como_connect_error_y_es_not_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # El transporte real de httpx envuelve el fallo del apretón TLS en
    # `ConnectError`. Servidor local en claro que contesta texto a un ClientHello.
    from melora.providers import lastfm_client

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(5.0)
    port = server.getsockname()[1]

    def serve() -> None:
        try:
            connection, _ = server.accept()
            connection.recv(1024)
            connection.sendall(b"HTTP/1.1 400 not tls\r\n\r\n")
            connection.close()
        except OSError:
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    monkeypatch.setattr(lastfm_client, "API_URL", f"https://127.0.0.1:{port}/")
    http = httpx.Client(timeout=3.0, follow_redirects=False)
    try:
        with pytest.raises(LastFmError) as caught:
            LastFmClient(CREDENTIALS, http).love(SESSION_KEY, "A", "T")
        assert caught.value.delivery is Delivery.NOT_SENT
    finally:
        http.close()
        server.close()
        thread.join(timeout=5)


# ---------------------------------------------------------------- error_code


@pytest.mark.parametrize(
    ("error_code", "kind", "delivery"),
    [
        (5, LastFmErrorKind.PERMANENT, Delivery.REJECTED),
        (99, LastFmErrorKind.PERMANENT, Delivery.REJECTED),
        (15, LastFmErrorKind.PERMANENT, Delivery.REJECTED),
        (9, LastFmErrorKind.TOKEN_INVALID, Delivery.REJECTED),
        (4, LastFmErrorKind.TOKEN_INVALID, Delivery.REJECTED),
        (13, LastFmErrorKind.INSTANCE_REJECTED, Delivery.REJECTED),
        (26, LastFmErrorKind.INSTANCE_REJECTED, Delivery.REJECTED),
        (10, LastFmErrorKind.INSTANCE_REJECTED, Delivery.REJECTED),
        (29, LastFmErrorKind.UNAVAILABLE, Delivery.REJECTED),
        (11, LastFmErrorKind.UNAVAILABLE, Delivery.REJECTED),
        (16, LastFmErrorKind.UNAVAILABLE, Delivery.REJECTED),
        (8, LastFmErrorKind.UNAVAILABLE, Delivery.MAYBE_DELIVERED),
    ],
)
def test_error_code_del_cuerpo_en_metodos_de_escritura(
    error_code: int, kind: LastFmErrorKind, delivery: Delivery
) -> None:
    client, _ = _client(_json({"message": "texto", "error": error_code}, 400))
    with pytest.raises(LastFmError) as caught:
        client.scrobble(SESSION_KEY, [ScrobbleEntry("A", "T", 1)])
    assert (caught.value.kind, caught.value.delivery, caught.value.error_code) == (
        kind,
        delivery,
        error_code,
    )


def test_http_400_sin_codigo_es_rechazo_y_error_no_entero_es_dudoso() -> None:
    client, _ = _client(_json({"nada": 1}, 400))
    with pytest.raises(LastFmError) as caught:
        client.love(SESSION_KEY, "A", "T")
    assert caught.value.delivery is Delivery.REJECTED and caught.value.error_code is None

    client, _ = _client(_json({"error": "seis"}, 400))
    with pytest.raises(LastFmError) as caught:
        client.love(SESSION_KEY, "A", "T")
    assert caught.value.delivery is Delivery.MAYBE_DELIVERED


def test_ignored_code_5_y_error_code_5_tienen_reacciones_opuestas() -> None:
    entries = _body(_ok_entry("10", "5"), 0, 1)
    [result] = parse_scrobble_response(entries, ["10"])
    assert result.status is ScrobbleStatus.DAILY_LIMIT and result.ignored_code == 5
    client, _ = _client(_json({"error": 5, "message": "m"}, 400))
    with pytest.raises(LastFmError) as caught:
        client.scrobble(SESSION_KEY, [ScrobbleEntry("A", "T", 10)])
    assert caught.value.kind is LastFmErrorKind.PERMANENT and caught.value.delivery is Delivery.REJECTED


def test_un_ignored_code_desconocido_es_ignorada_sin_romper() -> None:
    [result] = parse_scrobble_response(_body(_ok_entry("10", "99"), 0, 1), ["10"])
    assert result.status is ScrobbleStatus.IGNORED and result.ignored_code == 99


@pytest.mark.parametrize("code", [-1, 2**31, 99999999999, "99999999999"])
def test_un_ignored_code_fuera_de_rango_no_confirma_el_lote(code: object) -> None:
    # Fuera del rango del CHECK de 0045 (int4, >= 1): sin respuesta fiable, nunca un `IGNORED`.
    entry = _ok_entry("10", "0")
    entry["ignoredMessage"] = {"code": code, "#text": ""}
    [result] = parse_scrobble_response(_body(entry, 0, 1), ["10"])
    assert result.status is ScrobbleStatus.UNCONFIRMED and result.ignored_code is None


def test_un_ignored_code_en_el_limite_del_rango_es_ignorada() -> None:
    [result] = parse_scrobble_response(_body(_ok_entry("10", str(2**31 - 1)), 0, 1), ["10"])
    assert result.status is ScrobbleStatus.IGNORED and result.ignored_code == 2**31 - 1


# ---------------------------------------------------------------- parser


def test_p1_fixture_m2_objeto_unico() -> None:
    [result] = parse_scrobble_response(FIXTURE_M2, ["1761800000"])
    assert result.status is ScrobbleStatus.IGNORED and result.ignored_code == 1


def test_p2_fixture_m5_se_casa_por_timestamp_y_no_por_posicion() -> None:
    results = parse_scrobble_response(FIXTURE_M5, SENT_M5)
    assert [(r.timestamp, r.status, r.ignored_code) for r in results] == [
        ("1761800003", ScrobbleStatus.ACCEPTED, 0),
        ("1761800004", ScrobbleStatus.IGNORED, 1),
        ("1761800005", ScrobbleStatus.ACCEPTED, 0),
    ]


def test_p2_el_cliente_devuelve_el_orden_enviado() -> None:
    client, _ = _client(_json(FIXTURE_M5))
    entries = [ScrobbleEntry("A", "T", int(timestamp)) for timestamp in SENT_M5]
    results = client.scrobble(SESSION_KEY, entries)
    assert [r.status for r in results] == [
        ScrobbleStatus.ACCEPTED,
        ScrobbleStatus.IGNORED,
        ScrobbleStatus.ACCEPTED,
    ]


@pytest.mark.parametrize("operation", ["love", "unlove"])
def test_el_33_en_love_y_unlove_es_pro_required_sin_enviar(operation: str) -> None:
    client, _ = _client(_json({"error": 33, "message": "Pro Required"}, 403))
    with pytest.raises(LastFmError) as caught:
        getattr(client, operation)(SESSION_KEY, "A", "T")
    assert (caught.value.kind, caught.value.error_code, caught.value.delivery) == (
        LastFmErrorKind.PRO_REQUIRED,
        33,
        Delivery.NOT_SENT,
    )


@pytest.mark.parametrize("operation", ["scrobble", "update_now_playing"])
def test_el_33_en_scrobble_y_now_playing_conserva_su_clasificacion(operation: str) -> None:
    client, _ = _client(_json({"error": 33, "message": "Pro Required"}, 403))
    call = (
        (lambda: client.scrobble(SESSION_KEY, [ScrobbleEntry("A", "T", 1)]))
        if operation == "scrobble"
        else (lambda: client.update_now_playing(SESSION_KEY, "A", "T"))
    )
    with pytest.raises(LastFmError) as caught:
        call()
    assert (caught.value.kind, caught.value.error_code, caught.value.delivery) == (
        LastFmErrorKind.PERMANENT,
        33,
        Delivery.REJECTED,
    )


@pytest.mark.parametrize(
    ("accepted", "ignored"),
    [(0, 0), (1, 0), (0, 2), (3, 0), ("x", "y"), (None, None), (True, 0)],
)
def test_p3_attr_incoherente_deja_el_lote_unconfirmed_tambien_con_ignored_cero(
    accepted: object, ignored: object
) -> None:
    body = _body([_ok_entry("1"), _ok_entry("2")], accepted, ignored)
    results = parse_scrobble_response(body, ["1", "2"])
    assert [r.status for r in results] == [ScrobbleStatus.UNCONFIRMED] * 2


def test_p3_attr_como_cadena_decimal_es_valido() -> None:
    results = parse_scrobble_response(_body([_ok_entry("1"), _ok_entry("2")], "2", "0"), ["1", "2"])
    assert [r.status for r in results] == [ScrobbleStatus.ACCEPTED] * 2


def test_p3_los_code_no_cuadran_con_attr() -> None:
    # attr dice 2 aceptadas, pero una entrada trae code 1.
    body = _body([_ok_entry("1"), _ok_entry("2", "1")], 2, 0)
    assert {r.status for r in parse_scrobble_response(body, ["1", "2"])} == {ScrobbleStatus.UNCONFIRMED}


@pytest.mark.parametrize(
    "entries",
    [
        [_ok_entry("1"), _ok_entry("3")],  # fila 2 sin entrada, entrada 3 sobrante
        [_ok_entry("1"), _ok_entry("1")],  # timestamp repetido
        [_ok_entry("1"), {**_ok_entry("2"), "timestamp": 2}],  # timestamp no cadena
    ],
)
def test_p4_filas_sin_entrada_que_les_case_quedan_unconfirmed(entries: list[dict[str, object]]) -> None:
    results = parse_scrobble_response(_body(entries, 2, 0), ["1", "2"])
    by_timestamp = {r.timestamp: r.status for r in results}
    assert by_timestamp["2"] is ScrobbleStatus.UNCONFIRMED
    assert ScrobbleStatus.ACCEPTED not in {by_timestamp["2"]}


def test_p4_timestamp_repetido_deja_unconfirmed_las_dos_filas_afectadas_y_no_la_otra() -> None:
    entries = [_ok_entry("1"), _ok_entry("1"), _ok_entry("2")]
    results = parse_scrobble_response(_body(entries, 3, 0), ["1", "2", "3"])
    assert [r.status for r in results] == [
        ScrobbleStatus.UNCONFIRMED,
        ScrobbleStatus.ACCEPTED,
        ScrobbleStatus.UNCONFIRMED,
    ]


@pytest.mark.parametrize("code", [None, "", "x", "1.5", -1.0, [0]])
def test_p4_code_ausente_o_raro_deja_el_lote_entero_unconfirmed(code: object) -> None:
    entry = _ok_entry("2")
    if code is None:
        del entry["ignoredMessage"]
    else:
        entry["ignoredMessage"] = {"code": code}
    results = parse_scrobble_response(_body([_ok_entry("1"), entry], 1, 1), ["1", "2"])
    assert [r.status for r in results] == [ScrobbleStatus.UNCONFIRMED] * 2


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        "texto",
        {},
        {"scrobbles": []},
        {"scrobbles": {"scrobble": []}},
        {"scrobbles": {"@attr": {"accepted": 1, "ignored": 0}}},
        {"scrobbles": {"@attr": {"accepted": 1, "ignored": 0}, "scrobble": "x"}},
        {"scrobbles": {"@attr": {"accepted": 1, "ignored": 0}, "scrobble": [1]}},
        {"error": 6, "scrobbles": {}},
    ],
)
def test_p4_cuerpos_que_no_se_entienden_son_unconfirmed_sin_excepcion(body: object) -> None:
    results = parse_scrobble_response(body, ["1"])
    assert [r.status for r in results] == [ScrobbleStatus.UNCONFIRMED]


def test_p4_una_excepcion_del_parser_es_unconfirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.providers import lastfm_client

    def explode(body: object, sent: list[str]) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(lastfm_client, "_match_scrobble_entries", explode)
    assert parse_scrobble_response(FIXTURE_M2, ["1761800000"])[0].status is ScrobbleStatus.UNCONFIRMED
