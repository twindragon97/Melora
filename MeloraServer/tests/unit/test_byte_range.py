"""Decisión de `Range`/`If-Range`/`If-None-Match` de ADR-0008 §5.2, sin HTTP."""

from __future__ import annotations

import pytest

from melora.media.byte_range import Delivery, decide_delivery

_ETAG = '"abc-original-v1"'
_SIZE = 1000


def _decide(
    *,
    range_header: str | None = None,
    if_range: str | None = None,
    if_none_match: str | None = None,
    size: int = _SIZE,
):
    return decide_delivery(
        size=size,
        etag=_ETAG,
        range_header=range_header,
        if_range_header=if_range,
        if_none_match_header=if_none_match,
    )


def test_sin_range_es_la_entidad_completa() -> None:
    decision = _decide()

    assert decision.delivery is Delivery.FULL
    assert (decision.first_byte, decision.last_byte, decision.length) == (0, 999, 1000)


@pytest.mark.parametrize(
    ("header", "first", "last"),
    [
        ("bytes=0-99", 0, 99),
        ("bytes=100-", 100, 999),
        ("bytes=-100", 900, 999),
        ("bytes=900-5000", 900, 999),
        ("bytes=-5000", 0, 999),
        ("bytes=999-999", 999, 999),
        ("BYTES=0-0", 0, 0),
    ],
)
def test_un_rango_satisfacible_es_parcial(header: str, first: int, last: int) -> None:
    decision = _decide(range_header=header)

    assert decision.delivery is Delivery.PARTIAL
    assert (decision.first_byte, decision.last_byte) == (first, last)


@pytest.mark.parametrize("header", ["bytes=1000-", "bytes=1000-1100", "bytes=5000-", "bytes=-0"])
def test_un_rango_no_satisfacible_es_416(header: str) -> None:
    assert _decide(range_header=header).delivery is Delivery.UNSATISFIABLE


def test_cualquier_rango_sobre_un_fichero_vacio_es_416() -> None:
    assert _decide(range_header="bytes=0-", size=0).delivery is Delivery.UNSATISFIABLE
    assert _decide(range_header="bytes=-5", size=0).delivery is Delivery.UNSATISFIABLE


@pytest.mark.parametrize(
    "header",
    [
        "bytes=0-99,200-299",  # múltiple: no se implementa multipart/byteranges
        "items=0-99",  # otra unidad
        "bytes=abc",
        "bytes=",
        "bytes=-",
        "bytes=99-0",  # último < primero: sintaxis inválida
        "0-99",
        f"bytes={'9' * 20}-0",  # `first` con más de 19 dígitos
        f"bytes=0-{'9' * 20}",  # `last` con más de 19 dígitos
        f"bytes=-{'9' * 20}",  # sufijo `bytes=-N` con más de 19 dígitos
        # El caso medido que motivó el límite: 5000 dígitos hacían que `int()`
        # lanzara `ValueError` (pasa de `sys.get_int_max_str_digits()`, 4300),
        # nadie lo capturaba y el servidor respondía 500 con traza, desde una
        # cabecera que controla quien llama. Los tres casos de 20 dígitos de
        # arriba prueban el borde del límite; éste prueba el defecto real.
        f"bytes=0-{'9' * 5000}",
    ],
)
def test_lo_que_no_se_implementa_o_no_se_entiende_se_ignora_y_va_completo(header: str) -> None:
    assert _decide(range_header=header).delivery is Delivery.FULL


def test_if_none_match_que_coincide_es_304_aunque_haya_range() -> None:
    decision = _decide(range_header="bytes=0-9", if_none_match=_ETAG)

    assert decision.delivery is Delivery.NOT_MODIFIED


@pytest.mark.parametrize("header", ['W/"abc-original-v1"', '"otro", "abc-original-v1"', "*"])
def test_if_none_match_usa_comparacion_debil_y_acepta_lista_y_asterisco(header: str) -> None:
    header = header.replace('"abc-original-v1"', _ETAG) if header != "*" else header

    assert _decide(if_none_match=header).delivery is Delivery.NOT_MODIFIED


def test_if_none_match_que_no_coincide_no_es_304() -> None:
    assert _decide(if_none_match='"otro"').delivery is Delivery.FULL


def test_if_range_que_coincide_mantiene_el_rango() -> None:
    assert _decide(range_header="bytes=0-9", if_range=_ETAG).delivery is Delivery.PARTIAL


@pytest.mark.parametrize("if_range", ['"otro"', f"W/{_ETAG}", "Wed, 21 Oct 2015 07:28:00 GMT"])
def test_if_range_que_no_coincide_descarta_el_rango_y_va_completo(if_range: str) -> None:
    assert _decide(range_header="bytes=0-9", if_range=if_range).delivery is Delivery.FULL


def test_if_range_sin_range_no_hace_nada() -> None:
    assert _decide(if_range='"otro"').delivery is Delivery.FULL
