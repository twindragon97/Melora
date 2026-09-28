"""`catalog/queries.py`: lo que no necesita PostgreSQL para probarse.

El recorrido de paginación contra datos reales y las dos consultas de
detalle viven en `tests/integration/test_catalog_queries.py`; aquí solo el
tope de `limit` (ADR-0011 §3) y la decodificación de cursor, que son
puramente de dominio.
"""

from __future__ import annotations

import base64
import uuid

import pytest

from melora.catalog.queries import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    InvalidCursorError,
    _clamp_limit,
    _decode_cursor,
    _encode_cursor,
)


def test_clamp_limit_deja_pasar_un_valor_dentro_de_rango() -> None:
    assert _clamp_limit(DEFAULT_LIMIT) == DEFAULT_LIMIT


def test_clamp_limit_recorta_por_encima_de_200() -> None:
    assert _clamp_limit(500) == MAX_LIMIT == 200


def test_clamp_limit_sube_un_valor_no_positivo_a_uno() -> None:
    assert _clamp_limit(0) == 1
    assert _clamp_limit(-10) == 1


def test_encode_y_decode_cursor_son_inversos() -> None:
    artist_id = uuid.uuid4()

    cursor = _encode_cursor("abba", artist_id)
    name, decoded_id = _decode_cursor(cursor)

    assert name == "abba"
    assert decoded_id == artist_id


def test_un_cursor_que_no_es_base64_valido_es_invalido() -> None:
    with pytest.raises(InvalidCursorError):
        _decode_cursor("no-es-base64url-!!")


def test_un_cursor_sin_separador_de_desempate_es_invalido() -> None:
    cursor = base64.urlsafe_b64encode(b"solo-un-nombre-sin-id").decode("ascii")
    with pytest.raises(InvalidCursorError):
        _decode_cursor(cursor)


def test_un_cursor_con_id_que_no_es_uuid_es_invalido() -> None:
    payload = "abba\x1fno-es-un-uuid"
    cursor = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")
    with pytest.raises(InvalidCursorError):
        _decode_cursor(cursor)
