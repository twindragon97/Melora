"""Elección del MBID de un artista: lo aprendido manda, un solo MBID de catálogo vale y los homónimos no eligen."""

from __future__ import annotations

from melora.listenbrainz.mbid_map import choose_mbid

MBID_A = "11111111-1111-1111-1111-111111111111"
MBID_B = "22222222-2222-2222-2222-222222222222"


def test_sin_nada_no_hay_mbid() -> None:
    assert choose_mbid(None, ()) is None


def test_un_solo_mbid_de_catalogo_vale() -> None:
    assert choose_mbid(None, [MBID_A]) == MBID_A


def test_el_mismo_mbid_repetido_no_es_un_homonimo() -> None:
    assert choose_mbid(None, [MBID_A, MBID_A]) == MBID_A


def test_dos_mbid_distintos_para_la_misma_clave_no_eligen_ninguno() -> None:
    assert choose_mbid(None, [MBID_A, MBID_B]) is None
    assert choose_mbid(None, [MBID_B, MBID_A]) is None


def test_lo_aprendido_gana_al_catalogo() -> None:
    assert choose_mbid(MBID_B, [MBID_A]) == MBID_B
