"""Reglas puras de playlists (M9 S2): fronteras de texto, mover y topes."""

from __future__ import annotations

import pytest

from melora.library.rules import (
    MAX_ITEMS_PER_PLAYLIST,
    MAX_PLAYLISTS_PER_USER,
    TextProblem,
    can_add_item,
    can_create_playlist,
    clean_description,
    clean_name,
    is_valid_move_target,
)


def test_nombre_vacio_tras_recortar_se_rechaza() -> None:
    assert clean_name("").problem is TextProblem.EMPTY
    assert clean_name("   \t ").problem is TextProblem.EMPTY


def test_nombre_de_un_caracter_cabe() -> None:
    assert clean_name("a").value == "a"


def test_nombre_se_mide_tras_recortar() -> None:
    assert clean_name("  " + "x" * 100 + "  ").value == "x" * 100


def test_nombre_de_101_se_rechaza() -> None:
    assert clean_name("x" * 101).problem is TextProblem.TOO_LONG


def test_longitud_cuenta_caracteres_no_bytes() -> None:
    assert clean_name("ñ" * 100).value == "ñ" * 100


@pytest.mark.parametrize("control", ["\n", "\t", "\x00", "\x7f", "\r"])
def test_nombre_con_caracter_de_control_interior_se_rechaza(control: str) -> None:
    assert clean_name(f"a{control}b").problem is TextProblem.CONTROL_CHARACTER


@pytest.mark.parametrize("invisible", ["​", "‮", "﻿", "\ud800"])
def test_nombre_y_descripcion_rechazan_formato_y_sustitutos_sueltos(invisible: str) -> None:
    assert clean_name(f"a{invisible}b").problem is TextProblem.CONTROL_CHARACTER
    assert clean_description(f"a{invisible}b").problem is TextProblem.CONTROL_CHARACTER


def test_nombre_con_acentos_y_emoji_se_acepta() -> None:
    assert clean_name("Canción ñandú 🎵").value == "Canción ñandú 🎵"


def test_descripcion_ausente_o_vacia_es_none() -> None:
    assert clean_description(None) == clean_description("  ") == clean_description("")
    assert clean_description("  ").value is None
    assert clean_description("  ").problem is None


def test_descripcion_de_300_cabe_y_301_no() -> None:
    assert clean_description("y" * 300).value == "y" * 300
    assert clean_description("y" * 301).problem is TextProblem.TOO_LONG


def test_descripcion_con_salto_de_linea_interior_se_rechaza() -> None:
    assert clean_description("a\nb").problem is TextProblem.CONTROL_CHARACTER


@pytest.mark.parametrize(
    ("to_index", "item_count", "valid"),
    [(-1, 3, False), (0, 3, True), (2, 3, True), (3, 3, False), (4, 3, False), (0, 0, False)],
)
def test_destino_de_mover_esta_en_rango(to_index: int, item_count: int, valid: bool) -> None:
    assert is_valid_move_target(to_index, item_count) is valid


def test_tope_de_items() -> None:
    assert can_add_item(MAX_ITEMS_PER_PLAYLIST - 1) is True
    assert can_add_item(MAX_ITEMS_PER_PLAYLIST) is False


def test_tope_de_playlists() -> None:
    assert can_create_playlist(MAX_PLAYLISTS_PER_USER - 1) is True
    assert can_create_playlist(MAX_PLAYLISTS_PER_USER) is False


def test_topes_aceptan_el_ajuste() -> None:
    assert can_add_item(2, limit=3) is True
    assert can_add_item(3, limit=3) is False
    assert can_create_playlist(1, limit=1) is False
