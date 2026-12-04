"""Los errores de configuración nombran la variable pero no repiten el valor.

El arranque vuelca estos mensajes al log, que ve cualquiera con acceso al panel
del equipo; un secreto pegado en la variable equivocada no debe acabar ahí.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from melora.platform.config import (
    BACKUP_TIMEZONE_ENV,
    PREFERRED_SOURCE_FORMAT_ENV,
    ConfigurationError,
    _flag,
    parse_backup_timezone,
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
