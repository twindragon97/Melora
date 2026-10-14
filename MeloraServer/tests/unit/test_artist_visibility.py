"""`catalog/artist_visibility.py`: forma del predicado único (ADR-0020 §3.1.2).

Que el predicado filtre bien contra datos reales lo prueban las de integración;
aquí se fija que la regla vive en un solo sitio y qué condiciones contiene.
"""

from __future__ import annotations

from melora.catalog import queries
from melora.catalog.artist_visibility import artist_visible_sql


def test_el_predicado_exige_audio_available_y_no_solo_que_exista_el_asset() -> None:
    sql = artist_visible_sql("a")

    assert "vaa.state = 'available'" in sql


def test_el_predicado_acepta_album_track_y_no_usa_primary_artist_id() -> None:
    sql = artist_visible_sql("a")

    assert "album_track" in sql
    assert "primary_artist_id" not in sql


def test_el_predicado_usa_el_alias_que_se_le_pasa() -> None:
    sql = artist_visible_sql("x")

    assert "vta.artist_id = x.id" in sql
    assert "vtb.artist_id = x.id" in sql


def test_listado_y_pagina_directa_reutilizan_el_mismo_predicado() -> None:
    fragment = artist_visible_sql("a")

    for statement in (
        queries._LIST_ARTISTS_FIRST_PAGE_SQL,
        queries._LIST_ARTISTS_AFTER_CURSOR_SQL,
        queries._SELECT_ARTIST_SQL,
    ):
        assert fragment in str(statement)
