"""Configuración de Last.fm (M21 S2, U-K): credenciales, secreto fuera del entorno y URL pública."""

from __future__ import annotations

import logging
import os
import re

import pytest

from melora.platform import config
from melora.platform.config import (
    LASTFM_API_KEY_ENV,
    LASTFM_SHARED_SECRET_ENV,
    PUBLIC_URL_ENV,
    ConfigurationError,
    load_lastfm_credentials,
    load_public_url,
)

_SECRET = "s3cr3t-value-do-not-leak"
_KEY = "api-key-value-do-not-leak"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "load_dotenv_into_environ", lambda: None)
    monkeypatch.setattr(config, "_lastfm_credentials_loaded", False)
    monkeypatch.setattr(config, "_public_url_http_warned", False)
    for name in (LASTFM_API_KEY_ENV, LASTFM_SHARED_SECRET_ENV, PUBLIC_URL_ENV):
        monkeypatch.delenv(name, raising=False)


def test_ninguna_variable_es_no_configurado() -> None:
    assert load_lastfm_credentials() is None


def test_variables_vacias_cuentan_como_ausentes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LASTFM_API_KEY_ENV, "")
    monkeypatch.setenv(LASTFM_SHARED_SECRET_ENV, "")
    assert load_lastfm_credentials() is None


def test_las_dos_configuran_y_el_secreto_sale_del_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LASTFM_API_KEY_ENV, _KEY)
    monkeypatch.setenv(LASTFM_SHARED_SECRET_ENV, _SECRET)

    credentials = load_lastfm_credentials()

    assert credentials is not None
    assert credentials.api_key == _KEY
    assert credentials.shared_secret == _SECRET
    assert LASTFM_SHARED_SECRET_ENV not in os.environ
    assert LASTFM_SHARED_SECRET_ENV in config._discarded_env_variables


def test_segunda_lectura_devuelve_lo_mismo_aunque_el_secreto_ya_no_este(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(LASTFM_API_KEY_ENV, _KEY)
    monkeypatch.setenv(LASTFM_SHARED_SECRET_ENV, _SECRET)
    first = load_lastfm_credentials()

    assert load_lastfm_credentials() is first


def test_repr_no_muestra_clave_ni_secreto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LASTFM_API_KEY_ENV, _KEY)
    monkeypatch.setenv(LASTFM_SHARED_SECRET_ENV, _SECRET)
    credentials = load_lastfm_credentials()

    assert _SECRET not in repr(credentials)
    assert _KEY not in repr(credentials)
    assert _SECRET not in str(credentials)


def test_solo_la_clave_es_error_sin_el_valor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LASTFM_API_KEY_ENV, _KEY)

    with pytest.raises(ConfigurationError) as excinfo:
        load_lastfm_credentials()

    assert LASTFM_SHARED_SECRET_ENV in str(excinfo.value)
    assert _KEY not in str(excinfo.value)


def test_solo_el_secreto_es_error_sin_el_valor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LASTFM_SHARED_SECRET_ENV, _SECRET)

    with pytest.raises(ConfigurationError) as excinfo:
        load_lastfm_credentials()

    assert LASTFM_API_KEY_ENV in str(excinfo.value)
    assert _SECRET not in str(excinfo.value)


def test_el_error_se_repite_en_cada_intento(monkeypatch: pytest.MonkeyPatch) -> None:
    """Un arranque fallido no se "cura" en la segunda lectura al haber retirado el secreto."""
    monkeypatch.setenv(LASTFM_SHARED_SECRET_ENV, _SECRET)
    with pytest.raises(ConfigurationError):
        load_lastfm_credentials()
    with pytest.raises(ConfigurationError):
        load_lastfm_credentials()


# --- MELORA_PUBLIC_URL ---------------------------------------------------------------


def test_url_ausente_es_none() -> None:
    assert load_public_url() is None


def test_url_vacia_es_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, "  ")
    assert load_public_url() is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://melora.example.com", "https://melora.example.com"),
        ("https://melora.example.com/", "https://melora.example.com"),
        ("https://melora.example.com:8443/melora/", "https://melora.example.com:8443/melora"),
    ],
)
def test_url_https_valida_se_normaliza(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, raw: str, expected: str
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, raw)
    with caplog.at_level(logging.WARNING, logger=config.__name__):
        assert load_public_url() == expected
    assert not caplog.records


def test_el_aviso_de_http_sale_una_sola_vez_por_proceso(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, "http://192.168.1.10:8000")
    with caplog.at_level(logging.WARNING, logger=config.__name__):
        assert load_public_url() == "http://192.168.1.10:8000"
        assert load_public_url() == "http://192.168.1.10:8000"
    assert len(caplog.records) == 1


def test_https_nunca_avisa_aunque_se_llame_dos_veces(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, "https://melora.example.com")
    with caplog.at_level(logging.WARNING, logger=config.__name__):
        load_public_url()
        load_public_url()
    assert not caplog.records


def test_url_http_con_ip_de_lan_es_valida_y_avisa(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, "http://192.168.1.10:8000/")
    with caplog.at_level(logging.WARNING, logger=config.__name__):
        assert load_public_url() == "http://192.168.1.10:8000"
    assert any("http" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize(
    ("raw", "mostrado"),
    [
        ("ftp://melora.example.com", "ftp://***"),
        ("melora.example.com", "***"),
        ("//melora.example.com", "***"),
        ("http:///ruta", "http://***"),
    ],
)
def test_url_invalida_es_error_claro_sin_repetir_lo_que_no_es_una_url(
    monkeypatch: pytest.MonkeyPatch, raw: str, mostrado: str
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, raw)

    with pytest.raises(ConfigurationError, match=re.escape(f"recibido <{mostrado}>")) as excinfo:
        load_public_url()

    assert PUBLIC_URL_ENV in str(excinfo.value)


@pytest.mark.parametrize("raw", ["admin:SECRET", "SECRETTOKEN", "SECRET"])
def test_valor_que_no_es_url_no_se_repite_en_el_error(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, raw)

    with pytest.raises(ConfigurationError, match=PUBLIC_URL_ENV) as excinfo:
        load_public_url()

    assert "SECRET" not in str(excinfo.value)
    assert "recibido <***>" in str(excinfo.value)


@pytest.mark.parametrize(
    "raw",
    [
        "http://u:12/SECRET@host",
        "https://melora.example.com/a@b",
        "https://melora.example.com/api@SECRET",
        "http://h/x@SECRET/more",
        "http://h/a＠SECRET",
        "http://h/a﹫SECRET",
        "http://h/p@SECRET#f",
    ],
)
def test_arroba_en_cualquier_parte_se_rechaza(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, raw)

    with pytest.raises(ConfigurationError, match="credenciales ni `@`") as excinfo:
        load_public_url()

    mensaje = str(excinfo.value)
    assert "SECRET" not in mensaje
    assert re.search(r"recibido <https?://\*\*\*>", mensaje)


@pytest.mark.parametrize(
    ("raw", "mostrado"),
    [
        ("https://melora.example.com?x=s3cr3t-Valor", "https://melora.example.com"),
        ("https://melora.example.com/#s3cr3t-Valor", "https://melora.example.com"),
        ("https://melora.example.com/a?", "https://melora.example.com"),
        ("https://h/a?t=1#s3cr3t-Valor", "https://h"),
        ("https://h/a#f?s3cr3t-Valor", "https://h"),
        ("https://melora.example.com/?token=abc@def", "https://***"),
        ("https://melora.example.com/#frag=abc@def", "https://***"),
        ("https://host/;token=ABC", "https://host"),
        ("https://melora.example.com/a;b", "https://melora.example.com"),
        ("http://[fe80::1]:8000/a;b", "http://[fe80::1]:8000"),
        ("https://melora.example.com/api@SECRET", "https://***"),
        ("http://h/x@SECRET/more", "http://***"),
        ("http://h/a＠SECRET", "http://***"),
        ("http://h/a﹫SECRET", "http://***"),
        ("http://h/p@SECRET#f", "http://***"),
        ("https://u:p/ss@melora.example.com", "https://***"),
        ("https://u:SECRET", "https://***"),
        ("https://host:SECRET/", "https://***"),
        ("https://melora.example.com:notaport", "https://***"),
        ("https://u:SECRET＠host", "https://***"),
        ("https://u:SECRET＠host/?x=ABC", "https://***"),
        ("https://SECRET＠host/a?x=1", "https://***"),
        ("http://a b/;x", "http://***"),
        ("http://h\\SECRET/;x", "http://***"),
        ("http://u%3Ap%40h/;x", "http://***"),
    ],
)
def test_url_con_query_o_fragmento_no_los_repite_en_el_error(
    monkeypatch: pytest.MonkeyPatch, raw: str, mostrado: str
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, raw)

    with pytest.raises(ConfigurationError, match=PUBLIC_URL_ENV) as excinfo:
        load_public_url()

    mensaje = str(excinfo.value)
    assert "s3cr3t-Valor" not in mensaje
    for secreto in ("ABC", "SECRET"):
        assert secreto not in mensaje
    assert f"recibido <{mostrado}>" in mensaje


def test_host_con_porcentaje_se_rechaza_salvo_zona_ipv6(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, "http://user%3Apass%40host")
    with pytest.raises(ConfigurationError, match="el host no puede llevar") as excinfo:
        load_public_url()
    assert "pass" not in str(excinfo.value)
    assert "recibido <http://***>" in str(excinfo.value)

    monkeypatch.setenv(PUBLIC_URL_ENV, "http://[fe80::1%25eth0]:8000")
    assert load_public_url() == "http://[fe80::1%25eth0]:8000"


def test_host_con_porcentaje_de_ancho_completo_se_rechaza(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # U+FF05 normaliza a `%` bajo NFKC: sin normalizar antes de comprobar el
    # host, una credencial codificada pasaría como nombre de host.
    monkeypatch.setenv(PUBLIC_URL_ENV, "http://u％3Ap％40h")

    with pytest.raises(ConfigurationError, match="el host no puede llevar") as excinfo:
        load_public_url()

    assert "recibido <http://***>" in str(excinfo.value)


def test_url_con_credenciales_no_las_repite_en_el_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, "https://user:pass@melora.example.com")

    with pytest.raises(ConfigurationError, match="usuario ni contraseña") as excinfo:
        load_public_url()

    assert "pass" not in str(excinfo.value)
    assert "recibido <https://***>" in str(excinfo.value)


@pytest.mark.parametrize(
    ("raw", "filtrados"),
    [
        ("https://u:p@ss@melora.example.com", ["p@ss", "ss", "u:p"]),
        ("user:pass@melora.example.com", ["pass", "user"]),
        ("user:p//ss@melora.example.com", ["user", "p//ss", "ss"]),
        ("http:/u:pa//ss@melora.example.com", ["u:pa", "pa//ss", "ss"]),
    ],
)
def test_error_de_url_tapa_toda_la_credencial(
    monkeypatch: pytest.MonkeyPatch, raw: str, filtrados: list[str]
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, raw)

    with pytest.raises(ConfigurationError, match=PUBLIC_URL_ENV) as excinfo:
        load_public_url()

    mensaje = str(excinfo.value)
    assert "melora.example.com" not in mensaje
    for secreto in filtrados:
        assert secreto not in mensaje


@pytest.mark.parametrize(
    "raw",
    [
        '"http://x:8000"',
        "'http://x:8000'",
        '  "http://x:8000"  ',
        '"  http://x:8000  "',
    ],
)
def test_url_envuelta_en_comillas_se_acepta(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, raw)
    assert load_public_url() == "http://x:8000"


def test_comilla_final_deja_el_puerto_ilegible_y_no_se_repite_el_valor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, 'http://x:8000"')

    with pytest.raises(ConfigurationError, match=r"recibido <http://\*\*\*>"):
        load_public_url()


@pytest.mark.parametrize("raw", ['"http://x:8000', "\"http://x:8000'"])
def test_comillas_desparejadas_son_error_sin_repetir_el_valor(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, raw)

    with pytest.raises(ConfigurationError, match=rf"{PUBLIC_URL_ENV}.*recibido <\*\*\*>"):
        load_public_url()


@pytest.mark.parametrize("raw", ['""', "''", '" "'])
def test_solo_comillas_cuenta_como_vacia(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, raw)
    assert load_public_url() is None


def test_solo_se_quita_un_par_de_comillas(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PUBLIC_URL_ENV, "\"\"http://x:8000\"\"")

    with pytest.raises(ConfigurationError, match=PUBLIC_URL_ENV):
        load_public_url()


def test_sin_url_no_hay_cb(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sin URL pública la vinculación funciona sin `cb`: el cargador lo expresa con `None`."""
    monkeypatch.delenv(PUBLIC_URL_ENV, raising=False)
    assert load_public_url() is None
