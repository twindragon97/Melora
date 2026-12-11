"""Camino de lectura de `LastFmClient`, sin red."""

from __future__ import annotations

import logging
from collections.abc import Callable
from urllib.parse import parse_qs

import httpx
import pytest

from melora.platform.config import LastFmCredentials
from melora.providers.lastfm_client import (
    READ_METHODS,
    LastFmClient,
    LastFmReadError,
    LastFmReadErrorKind,
    _read_error_from_code,
)

API_KEY = "KEY-0123456789abcdef"
SECRET = "SECRET-fedcba9876543210"
CREDENTIALS = LastFmCredentials(api_key=API_KEY, shared_secret=SECRET)
Handler = Callable[[httpx.Request], httpx.Response]
Kind = LastFmReadErrorKind


def _client(handler: Handler) -> tuple[LastFmClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = httpx.Client(transport=httpx.MockTransport(record), follow_redirects=False)
    return LastFmClient(CREDENTIALS, http), seen


def _json(body: object, status: int = 200) -> Handler:
    return lambda request: httpx.Response(status, json=body)


def _form(request: httpx.Request) -> dict[str, str]:
    return {key: value[0] for key, value in parse_qs(request.content.decode()).items()}


def test_lectura_es_post_sin_firma_ni_sk_y_con_la_clave_solo_en_el_cuerpo() -> None:
    client, seen = _client(_json({"similarartists": {"artist": []}}))

    body = client.read("artist.getSimilar", {"artist": "Cher", "limit": "50"})

    assert body == {"similarartists": {"artist": []}}
    request = seen[0]
    assert request.method == "POST"
    assert API_KEY not in str(request.url)
    assert request.url.query == b""
    assert _form(request) == {
        "method": "artist.getSimilar",
        "api_key": API_KEY,
        "artist": "Cher",
        "limit": "50",
        "format": "json",
    }


def test_parametros_vacios_no_salen() -> None:
    client, seen = _client(_json({}))
    client.read("artist.getSimilar", {"artist": "Cher", "mbid": ""})
    assert "mbid" not in _form(seen[0])


def test_un_parametro_no_puede_sobrescribir_method_ni_api_key() -> None:
    client, seen = _client(_json({}))
    client.read("artist.getSimilar", {"artist": "Cher", "method": "auth.getMobileSession", "api_key": "OTRA"})
    form = _form(seen[0])
    assert form["method"] == "artist.getSimilar"
    assert form["api_key"] == API_KEY


def test_un_defecto_de_programacion_en_la_lectura_es_transitorio_pero_se_registra(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise KeyError("secreto-que-no-sale")

    client, _ = _client(broken)
    with caplog.at_level(logging.WARNING), pytest.raises(LastFmReadError) as raised:
        client.read("artist.getSimilar", {"artist": "Cher"})
    assert raised.value.kind is Kind.TRANSIENT
    assert "KeyError" in caplog.text
    assert "secreto-que-no-sale" not in caplog.text and API_KEY not in caplog.text


def test_metodo_fuera_de_la_lista_cerrada_no_sale() -> None:
    client, seen = _client(_json({}))
    with pytest.raises(ValueError):
        client.read("track.scrobble", {})
    assert seen == []
    assert all(not method.startswith(("auth.", "track.love")) for method in READ_METHODS)


def test_200_con_error_6_lanza_y_no_devuelve_vacio() -> None:
    client, _ = _client(_json({"message": "The artist you supplied could not be found", "error": 6}))
    with pytest.raises(LastFmReadError) as raised:
        client.read("artist.getSimilar", {"artist": "Nadie"})
    assert raised.value.kind is Kind.UNKNOWN_ENTITY
    assert raised.value.error_code == 6


def test_track_get_info_se_acepta_y_su_error_6_es_entidad_desconocida() -> None:
    assert "track.getInfo" in READ_METHODS
    client, seen = _client(_json({"track": {"duration": "180000"}}))
    assert client.read("track.getInfo", {"artist": "Cher", "track": "Believe", "autocorrect": "0"}) == {
        "track": {"duration": "180000"}
    }
    assert len(seen) == 1
    client, _ = _client(_json({"message": "Track not found", "error": 6}))
    with pytest.raises(LastFmReadError) as raised:
        client.read("track.getInfo", {"artist": "Cher", "track": "Nada"})
    assert raised.value.kind is Kind.UNKNOWN_ENTITY
    assert raised.value.error_code == 6


def test_artist_get_top_tracks_se_acepta() -> None:
    assert "artist.getTopTracks" in READ_METHODS
    body = {"toptracks": {"track": [], "@attr": {"artist": "Cher"}}}
    client, seen = _client(_json(body))
    assert client.read("artist.getTopTracks", {"artist": "Cher", "limit": "50", "autocorrect": "1"}) == body
    assert _form(seen[0])["method"] == "artist.getTopTracks"


def test_tag_get_top_tracks_se_acepta_y_su_error_6_es_entidad_desconocida() -> None:
    assert "tag.getTopTracks" in READ_METHODS
    body = {"tracks": {"track": [], "@attr": {"tag": "pop"}}}
    client, seen = _client(_json(body))
    assert client.read("tag.getTopTracks", {"tag": "pop", "limit": "50"}) == body
    assert _form(seen[0])["method"] == "tag.getTopTracks"
    client, _ = _client(_json({"message": "Tag not found", "error": 6}))
    with pytest.raises(LastFmReadError) as raised:
        client.read("tag.getTopTracks", {"tag": "nada"})
    assert raised.value.kind is Kind.UNKNOWN_ENTITY
    assert raised.value.error_code == 6


def test_error_6_en_tag_y_track_es_entidad_desconocida_en_la_tabla() -> None:
    assert _read_error_from_code("tag.getTopTracks", 6).kind is Kind.UNKNOWN_ENTITY
    assert _read_error_from_code("track.getInfo", 6).kind is Kind.UNKNOWN_ENTITY


def test_404_con_error_6_en_user_es_usuario_desconocido() -> None:
    client, _ = _client(_json({"message": "User not found", "error": 6}, status=404))
    with pytest.raises(LastFmReadError) as raised:
        client.read("user.getTopArtists", {"user": "nadie"})
    assert raised.value.kind is Kind.UNKNOWN_USER


@pytest.mark.parametrize(
    ("status", "code", "kind"),
    [
        (200, 29, Kind.RATE_LIMITED),
        (429, 29, Kind.RATE_LIMITED),
        (200, 11, Kind.TRANSIENT),
        (200, 16, Kind.TRANSIENT),
        (200, 8, Kind.TRANSIENT),
        (403, 10, Kind.INSTANCE_REJECTED),
        (200, 26, Kind.INSTANCE_REJECTED),
        (403, 33, Kind.PRO_REQUIRED),
        (200, 4, Kind.UNREADABLE),
        (200, 9, Kind.UNREADABLE),
        (200, 13, Kind.UNREADABLE),
        (200, 17, Kind.UNREADABLE),
        (200, 999, Kind.UNREADABLE),
        (200, "6", Kind.MALFORMED),
        (200, True, Kind.MALFORMED),
        (200, None, Kind.MALFORMED),
    ],
)
def test_tabla_de_errores_de_lectura(status: int, code: object, kind: Kind) -> None:
    client, _ = _client(_json({"message": "m", "error": code}, status=status))
    with pytest.raises(LastFmReadError) as raised:
        client.read("user.getTopTracks", {"user": "u"})
    assert raised.value.kind is kind


def test_el_error_del_cuerpo_manda_sobre_el_codigo_http() -> None:
    # 500 con `error: 29` es limite de peticiones, no una caida generica.
    client, _ = _client(_json({"message": "m", "error": 29}, status=500))
    with pytest.raises(LastFmReadError) as raised:
        client.read("user.getTopTracks", {"user": "u"})
    assert raised.value.kind is Kind.RATE_LIMITED


@pytest.mark.parametrize("status", [500, 502, 503])
def test_5xx_sin_error_es_transitorio(status: int) -> None:
    client, _ = _client(lambda request: httpx.Response(status, text="boom"))
    with pytest.raises(LastFmReadError) as raised:
        client.read("user.getTopTracks", {"user": "u"})
    assert raised.value.kind is Kind.TRANSIENT


@pytest.mark.parametrize("status", [200, 404, 302])
def test_cuerpo_no_json_o_sin_forma_es_malformed(status: int) -> None:
    client, _ = _client(lambda request: httpx.Response(status, text="<html>"))
    with pytest.raises(LastFmReadError) as raised:
        client.read("user.getTopTracks", {"user": "u"})
    assert raised.value.kind is Kind.MALFORMED


def test_json_que_no_es_objeto_es_malformed() -> None:
    client, _ = _client(_json([1, 2]))
    with pytest.raises(LastFmReadError) as raised:
        client.read("user.getTopTracks", {"user": "u"})
    assert raised.value.kind is Kind.MALFORMED


def test_error_de_red_es_transitorio_sin_filtrar_la_url() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"fallo {request.url} {API_KEY}")

    client, _ = _client(boom)
    with pytest.raises(LastFmReadError) as raised:
        client.read("user.getTopTracks", {"user": "u"})
    assert raised.value.kind is Kind.TRANSIENT
    assert raised.value.__cause__ is None
    assert API_KEY not in str(raised.value)


def test_cuerpo_de_mas_de_1mb_es_transitorio() -> None:
    client, _ = _client(lambda request: httpx.Response(200, content=b"x" * 1_000_001))
    with pytest.raises(LastFmReadError) as raised:
        client.read("user.getTopTracks", {"user": "u"})
    assert raised.value.kind is Kind.TRANSIENT


def test_clave_y_usuario_no_aparecen_en_registros_ni_en_excepciones(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    client, _ = _client(_json({"message": f"User SomeUser {API_KEY}", "error": 6}, status=404))
    with pytest.raises(LastFmReadError) as raised:
        client.read("user.getTopArtists", {"user": "SomeUser"})
    exception_text = f"{raised.value} {raised.value!r} {raised.value.args}"
    for secret in (API_KEY, SECRET, "SomeUser"):
        assert secret not in exception_text
        assert secret not in caplog.text
    assert API_KEY not in repr(client)
