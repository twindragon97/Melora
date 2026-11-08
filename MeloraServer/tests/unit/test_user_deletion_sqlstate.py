"""Traducción de los SQLSTATE de `delete_user_account` a mensajes de consola."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import DBAPIError

from melora.identity.user_deletion import UserDeletionError, _translate_function_failure


def _db_error(sqlstate: str) -> DBAPIError:
    orig = type("Orig", (Exception,), {"sqlstate": sqlstate})("detalle con 11111111-2222")
    return DBAPIError("SELECT ...", {}, orig)


def test_me007_es_cuenta_inexistente() -> None:
    translated = _translate_function_failure(_db_error("ME007"))
    assert isinstance(translated, UserDeletionError)
    assert "No existe ninguna cuenta" in str(translated)


def test_me008_es_ultimo_owner() -> None:
    translated = _translate_function_failure(_db_error("ME008"))
    assert isinstance(translated, UserDeletionError)
    assert "último Owner" in str(translated)


@pytest.mark.parametrize("sqlstate", ["ME009", "ME010", "ME011", "ME012", "ME013", "23503"])
def test_los_demas_no_se_traducen(sqlstate: str) -> None:
    assert _translate_function_failure(_db_error(sqlstate)) is None


def test_sin_sqlstate_no_se_traduce() -> None:
    error = DBAPIError("SELECT ...", {}, Exception("sin atributo"))
    assert _translate_function_failure(error) is None


def test_el_mensaje_no_arrastra_el_detalle_del_driver() -> None:
    translated = _translate_function_failure(_db_error("ME008"))
    assert translated is not None
    assert "11111111" not in str(translated)
