"""Las rutas de M8 reutilizan las reglas de visibilidad del catálogo, no las copian."""

from __future__ import annotations

from melora.catalog import queries
from melora.catalog.artist_visibility import artist_visible_sql
from melora.interfaces.http import listen_visibility
from melora.interfaces.http.local_track_search import ON_YOUR_SERVER_CONDITION_SQL


def test_visibilidad_de_pista_de_la_escucha_es_la_condicion_d150() -> None:
    assert ON_YOUR_SERVER_CONDITION_SQL in str(listen_visibility.TRACK_VISIBLE_TO_USER_SQL)


def test_visibilidad_de_pista_de_la_escucha_excluye_las_fusionadas() -> None:
    assert "t.merged_into_id IS NULL" in str(listen_visibility.TRACK_VISIBLE_TO_USER_SQL)


def test_visibilidad_de_artista_de_la_escucha_es_la_regla_unica() -> None:
    assert artist_visible_sql("a") in str(listen_visibility.ARTIST_VISIBLE_SQL)


def test_el_estante_pide_solo_artistas_visibles() -> None:
    assert artist_visible_sql("a") in str(queries._SELECT_VISIBLE_ARTISTS_SQL)
