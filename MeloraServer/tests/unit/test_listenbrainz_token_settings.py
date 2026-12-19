"""Token de ListenBrainz: carga, forma de UUID y que el valor no se escape."""

from __future__ import annotations

import pytest

from melora.platform import config
from melora.platform.config import (
    LISTENBRAINZ_TOKEN_ENV,
    ConfigurationError,
    ListenBrainzToken,
    load_listenbrainz_token,
)
from melora.platform.config_validation import validate_configuration

_TOKEN = "00000000-0000-4000-8000-000000000000"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "load_dotenv_into_environ", lambda: None)
    monkeypatch.delenv(LISTENBRAINZ_TOKEN_ENV, raising=False)


def test_ausente_es_none() -> None:
    assert load_listenbrainz_token() is None


@pytest.mark.parametrize("raw", ["", "   "])
def test_vacia_es_none(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv(LISTENBRAINZ_TOKEN_ENV, raw)
    assert load_listenbrainz_token() is None


def test_forma_valida_devuelve_el_valor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LISTENBRAINZ_TOKEN_ENV, f"  {_TOKEN}  ")
    assert load_listenbrainz_token() == ListenBrainzToken(value=_TOKEN)


@pytest.mark.parametrize(
    "raw",
    [
        "00000000-0000-4000-8000-00000000000",  # un carácter menos
        "00000000-0000-4000-8000-0000000000000",  # uno más
        "0000000000004000800000000000000000",  # sin guiones
        "zzzzzzzz-0000-4000-8000-000000000000",  # no hexadecimal
        "00000000-0000-4000 8000-000000000000",  # espacio dentro
        f'"{_TOKEN}"',  # comillas
        "token-inventado-que-no-debe-salir",
    ],
)
def test_forma_invalida_es_error_sin_el_valor(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv(LISTENBRAINZ_TOKEN_ENV, raw)

    with pytest.raises(ConfigurationError) as excinfo:
        load_listenbrainz_token()

    assert LISTENBRAINZ_TOKEN_ENV in str(excinfo.value)
    assert raw not in str(excinfo.value)


def test_repr_y_str_no_muestran_el_valor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LISTENBRAINZ_TOKEN_ENV, _TOKEN)
    token = load_listenbrainz_token()

    assert token is not None
    assert _TOKEN not in repr(token)
    assert _TOKEN not in str(token)


def test_la_validacion_de_arranque_lo_dispara(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LISTENBRAINZ_TOKEN_ENV, "no-es-un-uuid")

    errors = validate_configuration()

    assert any(LISTENBRAINZ_TOKEN_ENV in str(error) for error in errors)
    assert not any("no-es-un-uuid" in str(error) for error in errors)
