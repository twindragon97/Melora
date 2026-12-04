"""Los errores de configuración nombran la variable pero no repiten el valor.

El arranque vuelca estos mensajes al log, que ve cualquiera con acceso al panel
del equipo; un secreto pegado en la variable equivocada no debe acabar ahí.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import pytest

from melora.matching.settings import ScoreWeights
from melora.platform import config
from melora.platform.config import (
    BACKUP_TIMEZONE_ENV,
    ENVIRONMENT_ENV,
    MATCHING_SCORE_WEIGHTS_ENV,
    MUSICBRAINZ_CONTACT_ENV,
    PREFERRED_SOURCE_FORMAT_ENV,
    ConfigurationError,
    Environment,
    _flag,
    _score_weights,
    load_musicbrainz_contact,
    parse_backup_timezone,
    parse_environment,
    parse_float_env,
    parse_int_env,
    parse_preferred_source_format,
)

_SECRET = "s3cr3t-Valor"
_FLAG_ENV = "MELORA_TEST_FLAG"


def _raise_int() -> object:
    return parse_int_env("MELORA_WORKER_SLOTS", _SECRET)


def _raise_float() -> object:
    return parse_float_env("MELORA_WORKER_LEASE_SECONDS", _SECRET)


def _raise_flag() -> object:
    return _flag(_FLAG_ENV, default=False)


def _raise_timezone() -> object:
    return parse_backup_timezone(_SECRET)


def _raise_format() -> object:
    return parse_preferred_source_format(_SECRET)


@pytest.mark.parametrize(
    ("call", "variable"),
    [
        (_raise_int, "MELORA_WORKER_SLOTS"),
        (_raise_float, "MELORA_WORKER_LEASE_SECONDS"),
        (_raise_flag, _FLAG_ENV),
        (_raise_timezone, BACKUP_TIMEZONE_ENV),
        (_raise_format, PREFERRED_SOURCE_FORMAT_ENV),
    ],
)
def test_error_names_the_variable_but_not_the_value(
    monkeypatch: pytest.MonkeyPatch, call: Callable[[], object], variable: str
) -> None:
    monkeypatch.setenv(_FLAG_ENV, _SECRET)

    with pytest.raises(ConfigurationError, match=variable) as excinfo:
        call()

    message = str(excinfo.value)
    assert variable in message
    assert _SECRET not in message
    assert _SECRET.lower() not in message
    assert f"{len(_SECRET)} caracteres" in message


def test_placeholder_message_counts_every_character_it_received(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_FLAG_ENV, "<cambiame>")

    with pytest.raises(ConfigurationError, match=_FLAG_ENV) as excinfo:
        _flag(_FLAG_ENV, default=False)

    assert "(llegaron 10 caracteres)" in str(excinfo.value)
    assert "cambiame" not in str(excinfo.value)


def test_musicbrainz_contact_accepts_an_email_between_angle_brackets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MUSICBRAINZ_CONTACT_ENV, "<admin@example.org>")

    assert load_musicbrainz_contact() == "<admin@example.org>"


def test_musicbrainz_contact_still_rejects_an_unedited_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MUSICBRAINZ_CONTACT_ENV, "<tu-contacto>")

    with pytest.raises(ConfigurationError, match="marcador"):
        load_musicbrainz_contact()


def test_unknown_score_weights_are_counted_not_repeated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MATCHING_SCORE_WEIGHTS_ENV, '{"s3cr3t-Valor": 1, "otro-Secreto": 2}')

    with pytest.raises(ConfigurationError, match=MATCHING_SCORE_WEIGHTS_ENV) as excinfo:
        _score_weights(ScoreWeights())

    message = str(excinfo.value)
    assert "nombra 2 peso(s) que no existen" in message
    assert _SECRET not in message
    assert "otro-Secreto" not in message
    assert "Los válidos son: [" in message


def test_unknown_environment_is_logged_without_its_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger=config.__name__):
        assert parse_environment(_SECRET) is Environment.PRODUCTION

    message = caplog.records[0].getMessage()
    assert ENVIRONMENT_ENV in message
    assert _SECRET not in message
    assert f"llegaron {len(_SECRET)} caracteres" in message
    assert "admitidos: development/production" in message
