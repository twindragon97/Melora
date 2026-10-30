"""U-L: cliente de Last.fm sin red (`httpx.MockTransport`), M21 §2.4."""

from __future__ import annotations

import logging
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from melora.lastfm.link_service import CALL_DEADLINE_SECONDS
from melora.platform.config import LastFmCredentials
from melora.providers.lastfm_client import (
    REQUEST_TIMEOUT,
    TOTAL_DEADLINE_SECONDS,
    USER_AGENT,
    LastFmClient,
    LastFmError,
    LastFmErrorKind,
    build_lastfm_http_client,
    sign_params,
)

API_KEY = "KEY-0123456789abcdef"
SECRET = "SECRET-fedcba9876543210"
TOKEN = "TOKEN-aaaabbbbcccc"
SESSION_KEY = "SK-zzzzyyyyxxxx"
USERNAME = "SomeUser"
SENSITIVE = (API_KEY, SECRET, TOKEN, SESSION_KEY)
CREDENTIALS = LastFmCredentials(api_key=API_KEY, shared_secret=SECRET)

Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler, public_url: str | None = None) -> tuple[LastFmClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = httpx.Client(transport=httpx.MockTransport(record), follow_redirects=False)
    return LastFmClient(CREDENTIALS, http, public_url), seen


def _json(body: object, status: int = 200) -> Handler:
    return lambda request: httpx.Response(status, json=body)


def _query(request: httpx.Request) -> dict[str, str]:
    return {key: value[0] for key, value in parse_qs(request.content.decode()).items()}


def test_firma_con_vector_conocido() -> None:
    # Cadena escrita a mano según /api/authspec (claves ordenadas, clave+valor, secreto al final):
    #   "api_keyxxxxxxxx" + "methodauth.getSession" + "tokenyyyyyy" + "mysecret"
    # y su MD5 calculado aparte con hashlib.
    params = {"method": "auth.getSession", "api_key": "xxxxxxxx", "token": "yyyyyy"}
    assert sign_params(params, "mysecret") == "f462da5c166769c6c6014860b36a02af"


def test_la_firma_ignora_format_y_callback_y_el_orden_de_entrada() -> None:
    base = {"method": "auth.getToken", "api_key": "k"}
    with_extras = {"format": "json", "callback": "https://x", **base}
    assert sign_params(with_extras, "s") == sign_params(dict(reversed(base.items())), "s")


def test_get_token_envia_metodo_clave_firma_y_format() -> None:
    client, seen = _client(_json({"token": TOKEN}))
    assert client.get_token() == TOKEN
    request = seen[0]
    assert request.url.scheme == "https" and request.url.host == "ws.audioscrobbler.com"
    assert request.url.path == "/2.0/"
    query = _query(request)
    assert query["method"] == "auth.getToken"
    assert query["api_key"] == API_KEY
    assert query["format"] == "json"
    assert query["api_sig"] == sign_params({"method": "auth.getToken", "api_key": API_KEY}, SECRET)


def test_get_token_respuesta_sin_token_es_unavailable() -> None:
    client, _ = _client(_json({"nada": 1}))
    with pytest.raises(LastFmError) as caught:
        client.get_token()
    assert caught.value.kind is LastFmErrorKind.UNAVAILABLE


def test_authorize_url_sin_cb() -> None:
    client, _ = _client(_json({}))
    assert client.authorize_url(TOKEN) == f"https://www.last.fm/api/auth/?api_key={API_KEY}&token={TOKEN}"


def test_authorize_url_compone_cb_con_la_ruta_del_callback_codificado() -> None:
    client, _ = _client(_json({}), public_url="https://melora.example.com:8443")
    url = client.authorize_url(TOKEN)
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "www.last.fm", "/api/auth/")
    assert (
        "cb=https%3A%2F%2Fmelora.example.com%3A8443%2Fapi%2Fv1%2Fintegrations%2Flastfm%2Fcallback" in url
    )
    assert parse_qs(parts.query)["cb"] == [
        "https://melora.example.com:8443/api/v1/integrations/lastfm/callback"
    ]
    assert parse_qs(parts.query)["token"] == [TOKEN]


@pytest.mark.parametrize("base", ["http://192.168.1.10:8000", "https://h.example/melora", "https://h.example/melora/"])
def test_cb_termina_en_la_ruta_del_callback_con_y_sin_subdirectorio(base: str) -> None:
    client, _ = _client(_json({}), public_url=base)
    cb = parse_qs(urlsplit(client.authorize_url(TOKEN)).query)["cb"][0]
    assert cb == base.rstrip("/") + "/api/v1/integrations/lastfm/callback"
    assert "//api" not in cb.split("://", 1)[1]


def test_cb_desde_load_public_url_real(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.platform import config

    monkeypatch.setattr(config, "load_dotenv_into_environ", lambda: None)
    monkeypatch.setenv(config.PUBLIC_URL_ENV, "http://192.168.1.10:8000/")
    client, _ = _client(_json({}), public_url=config.load_public_url())
    cb = parse_qs(urlsplit(client.authorize_url(TOKEN)).query)["cb"][0]
    assert cb == "http://192.168.1.10:8000/api/v1/integrations/lastfm/callback"


def test_cuerpo_que_gotea_mas_alla_del_plazo_total_es_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    from melora.providers import lastfm_client

    monkeypatch.setattr(lastfm_client, "TOTAL_DEADLINE_SECONDS", -1.0)
    client, _ = _client(_json({"token": TOKEN}))
    with pytest.raises(LastFmError) as caught:
        client.get_token()
    assert caught.value.kind is LastFmErrorKind.UNAVAILABLE


def test_unas_cabeceras_lentas_cuentan_para_el_plazo_total(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    from melora.providers import lastfm_client

    monkeypatch.setattr(lastfm_client, "TOTAL_DEADLINE_SECONDS", 0.05)

    def slow_headers(request: httpx.Request) -> httpx.Response:
        time.sleep(0.15)
        return httpx.Response(200, json={"token": TOKEN})

    client, _ = _client(slow_headers)
    with pytest.raises(LastFmError) as caught:
        client.get_token()
    assert caught.value.kind is LastFmErrorKind.UNAVAILABLE


def test_get_session_exito() -> None:
    client, seen = _client(_json({"session": {"name": USERNAME, "key": SESSION_KEY, "subscriber": 0}}))
    session = client.get_session(TOKEN)
    assert (session.session_key, session.username) == (SESSION_KEY, USERNAME)
    query = _query(seen[0])
    assert query["method"] == "auth.getSession" and query["token"] == TOKEN
    signed = {"method": "auth.getSession", "api_key": API_KEY, "token": TOKEN}
    assert query["api_sig"] == sign_params(signed, SECRET)
    assert SESSION_KEY not in repr(session) and USERNAME not in repr(session)


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        (14, LastFmErrorKind.NOT_YET_AUTHORIZED),
        (15, LastFmErrorKind.TOKEN_INVALID),
        (4, LastFmErrorKind.TOKEN_INVALID),
        (9, LastFmErrorKind.TOKEN_INVALID),
        (10, LastFmErrorKind.INSTANCE_REJECTED),
        (13, LastFmErrorKind.INSTANCE_REJECTED),
        (26, LastFmErrorKind.INSTANCE_REJECTED),
        (11, LastFmErrorKind.UNAVAILABLE),
        (16, LastFmErrorKind.UNAVAILABLE),
        (29, LastFmErrorKind.UNAVAILABLE),
        (999, LastFmErrorKind.UNAVAILABLE),
    ],
)
def test_get_session_mapea_codigos_de_error(code: int, kind: LastFmErrorKind) -> None:
    client, _ = _client(_json({"error": code, "message": f"msg {TOKEN} {SECRET}"}))
    with pytest.raises(LastFmError) as caught:
        client.get_session(TOKEN)
    assert caught.value.kind is kind
    assert caught.value.code == code
    assert not any(secret in str(caught.value) + repr(caught.value) for secret in SENSITIVE)


def _call_method(client: LastFmClient, method: str) -> None:
    if method == "auth.getToken":
        client.get_token()
    else:
        client.get_session(TOKEN)


@pytest.mark.parametrize(
    ("method", "code", "kind"),
    [
        ("auth.getToken", 4, LastFmErrorKind.INSTANCE_REJECTED),
        ("auth.getSession", 4, LastFmErrorKind.TOKEN_INVALID),
        ("auth.getSession", 15, LastFmErrorKind.TOKEN_INVALID),
        ("auth.getToken", 9, LastFmErrorKind.TOKEN_INVALID),
        ("auth.getSession", 9, LastFmErrorKind.TOKEN_INVALID),
        *[
            (method, code, LastFmErrorKind.PERMANENT)
            for method in ("auth.getToken", "auth.getSession")
            for code in (2, 3, 5, 6, 7, 27)
        ],
        *[
            (method, code, kind)
            for method in ("auth.getToken", "auth.getSession")
            for code, kind in (
                (14, LastFmErrorKind.NOT_YET_AUTHORIZED),
                (11, LastFmErrorKind.UNAVAILABLE),
                (16, LastFmErrorKind.UNAVAILABLE),
                (8, LastFmErrorKind.UNAVAILABLE),
                (29, LastFmErrorKind.UNAVAILABLE),
            )
        ],
    ],
)
def test_errores_medidos_http_400_se_clasifican_por_metodo_y_codigo(
    method: str, code: int, kind: LastFmErrorKind
) -> None:
    client, _ = _client(_json({"message": "texto", "error": code}, status=400))
    with pytest.raises(LastFmError) as caught:
        _call_method(client, method)
    assert caught.value.kind is kind
    assert caught.value.code == code


def test_http_400_sin_cuerpo_legible_sigue_siendo_unavailable() -> None:
    client, _ = _client(lambda request: httpx.Response(400, text="<html>"))
    with pytest.raises(LastFmError) as caught:
        client.get_session(TOKEN)
    assert caught.value.kind is LastFmErrorKind.UNAVAILABLE and caught.value.code is None


def test_la_peticion_lleva_user_agent_identificable_y_no_el_de_httpx() -> None:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"token": TOKEN})

    # Se construye con el constructor real y se cambia sólo el transporte.
    real = build_lastfm_http_client()
    http = httpx.Client(
        transport=httpx.MockTransport(record), follow_redirects=False, headers=real.headers
    )
    LastFmClient(CREDENTIALS, http).get_token()
    agent = seen[0].headers["user-agent"]
    assert agent == USER_AGENT and not agent.startswith("python-httpx")


def test_error_de_red_es_unavailable_sin_filtrar_la_url() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("fallo", request=request)

    client, _ = _client(boom)
    with pytest.raises(LastFmError) as caught:
        client.get_session(TOKEN)
    error = caught.value
    assert error.kind is LastFmErrorKind.UNAVAILABLE and error.code is None
    assert error.__cause__ is None
    assert not any(secret in str(error) + repr(error) for secret in SENSITIVE)


def test_timeout_es_unavailable() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("lento", request=request)

    client, _ = _client(slow)
    with pytest.raises(LastFmError) as caught:
        client.get_token()
    assert caught.value.kind is LastFmErrorKind.UNAVAILABLE


@pytest.mark.parametrize("status", [500, 503, 302])
def test_5xx_y_redireccion_son_unavailable(status: int) -> None:
    client, _ = _client(lambda request: httpx.Response(status, text="<html>"))
    with pytest.raises(LastFmError) as caught:
        client.get_token()
    assert caught.value.kind is LastFmErrorKind.UNAVAILABLE


@pytest.mark.parametrize(
    "body",
    [
        {"session": "no soy un objeto"},
        {"session": {"name": USERNAME}},
        {"session": {"key": SESSION_KEY}},
        {"session": {"key": "", "name": USERNAME}},
        ["lista"],
    ],
)
def test_respuesta_malformada_es_unavailable(body: object) -> None:
    client, _ = _client(_json(body))
    with pytest.raises(LastFmError) as caught:
        client.get_session(TOKEN)
    assert caught.value.kind is LastFmErrorKind.UNAVAILABLE


def test_cuerpo_que_no_es_json_es_unavailable() -> None:
    client, _ = _client(lambda request: httpx.Response(200, text="no json"))
    with pytest.raises(LastFmError) as caught:
        client.get_session(TOKEN)
    assert caught.value.kind is LastFmErrorKind.UNAVAILABLE


def test_nada_sensible_en_logs_ni_repr(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    ok, _ = _client(_json({"session": {"name": USERNAME, "key": SESSION_KEY}}))
    ok.get_session(TOKEN)
    failing, _ = _client(_json({"error": 14, "message": TOKEN}))
    with pytest.raises(LastFmError):
        failing.get_session(TOKEN)
    for text in (caplog.text, repr(ok), repr(CREDENTIALS)):
        assert not any(secret in text for secret in SENSITIVE)


def test_now_playing_fallido_registra_solo_metodo_y_codigo(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    client, _ = _client(_json({"error": 7, "message": "texto de Last.fm sobre otra cosa"}))
    with pytest.raises(LastFmError):
        client.update_now_playing(SESSION_KEY, "Artista", "Pista")
    failures = [r.getMessage() for r in caplog.records if "write_failed" in r.getMessage()]
    assert failures == ["lastfm.write_failed method=track.updateNowPlaying error_code=7"]


def test_escritura_fallida_registra_el_mensaje_sin_caracteres_de_control(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    client, _ = _client(_json({"error": 7, "message": "uno\nFALSO INFO linea\r\x1b[31mdos"}))
    with pytest.raises(LastFmError):
        client.love(SESSION_KEY, "Artista", "Pista")
    failures = [r.getMessage() for r in caplog.records if "write_failed" in r.getMessage()]
    assert len(failures) == 1
    assert "\n" not in failures[0] and "\r" not in failures[0] and "\x1b" not in failures[0]
    assert "uno" in failures[0]


def test_los_plazos_del_cliente_caben_en_el_tope_duro_del_servicio() -> None:
    # R3-2: antes de las cabeceras rigen las fases (conexión + TLS + escritura + lectura);
    # con cuerpo, el plazo total + un trozo bloqueado. Ambos deben quedar bajo el tope del servicio.
    fases = (REQUEST_TIMEOUT.connect, REQUEST_TIMEOUT.read, REQUEST_TIMEOUT.write, REQUEST_TIMEOUT.pool)
    assert all(fase is not None for fase in fases)
    fase = max(fases)
    assert 4 * fase < CALL_DEADLINE_SECONDS
    assert TOTAL_DEADLINE_SECONDS + REQUEST_TIMEOUT.read < CALL_DEADLINE_SECONDS
