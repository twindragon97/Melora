"""Elección del MBID de un artista: un único MBID entre guardado, vecinos y catálogo vale y los homónimos no eligen."""

from __future__ import annotations

from melora.listenbrainz.mbid_map import choose_mbid

MBID_A = "11111111-1111-1111-1111-111111111111"
MBID_B = "22222222-2222-2222-2222-222222222222"
MBID_C = "33333333-3333-3333-3333-333333333333"


def test_sin_nada_no_hay_mbid() -> None:
    assert choose_mbid(None, (), ()) is None


def test_un_solo_mbid_de_catalogo_vale() -> None:
    assert choose_mbid(None, (), [MBID_A]) == MBID_A


def test_el_mismo_mbid_repetido_no_es_un_homonimo() -> None:
    assert choose_mbid(None, (), [MBID_A, MBID_A]) == MBID_A


def test_dos_mbid_distintos_en_el_catalogo_no_eligen_ninguno() -> None:
    assert choose_mbid(None, (), [MBID_A, MBID_B]) is None
    assert choose_mbid(None, (), [MBID_B, MBID_A]) is None


def test_un_solo_mbid_de_vecino_vale() -> None:
    assert choose_mbid(None, [MBID_A], ()) == MBID_A


def test_vecino_y_catalogo_iguales_valen() -> None:
    assert choose_mbid(None, [MBID_A], [MBID_A]) == MBID_A


def test_vecino_distinto_del_catalogo_no_elige_ninguno() -> None:
    assert choose_mbid(None, [MBID_B], [MBID_A]) is None


def test_dos_vecinos_distintos_no_eligen_ninguno() -> None:
    assert choose_mbid(None, [MBID_A, MBID_B], ()) is None


def test_lo_guardado_es_una_fuente_mas_y_no_gana() -> None:
    assert choose_mbid(MBID_C, [MBID_A, MBID_B], [MBID_A]) is None
    assert choose_mbid(MBID_A, (), [MBID_B]) is None
    assert choose_mbid(MBID_A, [MBID_B], ()) is None


def test_lo_guardado_sin_contradiccion_se_mantiene() -> None:
    assert choose_mbid(MBID_A, (), ()) == MBID_A
    assert choose_mbid(MBID_A, [MBID_A], [MBID_A.upper()]) == MBID_A


def test_un_mbid_invalido_se_ignora() -> None:
    assert choose_mbid(None, ["no-es-un-uuid"], [MBID_A]) == MBID_A
    assert choose_mbid(None, ["no-es-un-uuid"], ()) is None
    assert choose_mbid("basura", [MBID_B], ()) == MBID_B


def test_los_mbid_se_normalizan_antes_de_comparar() -> None:
    assert choose_mbid(None, [MBID_A.upper()], [MBID_A]) == MBID_A
