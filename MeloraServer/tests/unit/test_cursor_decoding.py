"""El cursor de paginación es entrada del cliente, y se valida como tal.

`_encode_cursor`/`_decode_cursor` son puras, así que esto no necesita base de
datos. Importa porque el cursor es lo único del contrato de catálogo que el
cliente devuelve al servidor (ADR-0011 §3: opaco, se copia y se reenvía), y un
cursor manipulado tiene que dar un error de cliente -- nunca un `500`, nunca un
`503` que clasifique entrada del cliente como avería del servidor, y nunca un
escaneo silencioso que ignore el cursor roto.

La hipótesis del `\\x00` la dejó abierta la auditoría de seguridad de M6 sin
poder resolverla (necesitaba una base). No hacía falta: se cierra rechazándolo
antes de que llegue a la base, que es donde había que hacerlo de todas formas.
"""

from __future__ import annotations

import base64
import uuid

import pytest

from melora.catalog.queries import (
    _CURSOR_FIELD_SEPARATOR,
    _CURSOR_NAME_MAX_LENGTH,
    _decode_cursor,
    _encode_cursor,
    InvalidCursorError,
)


def _cursor_con_nombre(name: str) -> str:
    """Un cursor bien formado salvo por su mitad `name_normalized`."""
    payload = f"{name}{_CURSOR_FIELD_SEPARATOR}{uuid.uuid4()}"
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")


def test_ida_y_vuelta() -> None:
    identificador = uuid.uuid4()
    nombre, decodificado = _decode_cursor(_encode_cursor("nebula choir", identificador))

    assert nombre == "nebula choir"
    assert decodificado == identificador


@pytest.mark.parametrize(
    "cursor",
    [
        "no-es-base64-%%%",
        "",
        base64.urlsafe_b64encode(b"sin-separador").decode("ascii"),
        base64.urlsafe_b64encode(
            f"nombre{_CURSOR_FIELD_SEPARATOR}no-es-uuid".encode()
        ).decode("ascii"),
    ],
)
def test_un_cursor_mal_formado_es_error_de_cliente(cursor: str) -> None:
    with pytest.raises(InvalidCursorError):
        _decode_cursor(cursor)


def test_un_nul_en_la_clave_de_orden_se_rechaza_antes_de_la_base() -> None:
    """El caso que la auditoría dejó como hipótesis.

    PostgreSQL no puede comparar un `text` con `\\x00`, así que sin este
    rechazo el fallo habría subido desde el driver: `503` clasificando entrada
    del cliente como base de datos caída, o `500` sin manejar. Las dos son
    respuestas equivocadas para un cursor que alguien manipuló.
    """
    with pytest.raises(InvalidCursorError):
        _decode_cursor(_cursor_con_nombre("nebula\x00choir"))


@pytest.mark.parametrize("control", ["\x01", "\x1e", "\t", "\n", "\x7f"])
def test_cualquier_caracter_de_control_se_rechaza(control: str) -> None:
    """`normalize_v1` colapsa todo `\\s` en espacio y no produce controles, así
    que ningún cursor legítimo los lleva: rechazarlos no descarta nada real.
    """
    with pytest.raises(InvalidCursorError):
        _decode_cursor(_cursor_con_nombre(f"nebula{control}choir"))


def test_una_clave_de_orden_desmedida_se_rechaza() -> None:
    with pytest.raises(InvalidCursorError):
        _decode_cursor(_cursor_con_nombre("a" * (_CURSOR_NAME_MAX_LENGTH + 1)))


def test_una_clave_de_orden_larga_pero_admisible_pasa() -> None:
    """El límite tiene que dejar pasar el caso frontera, o sería un tope que
    rechaza cursores válidos.
    """
    nombre = "a" * _CURSOR_NAME_MAX_LENGTH
    decodificado, _ = _decode_cursor(_cursor_con_nombre(nombre))

    assert decodificado == nombre
