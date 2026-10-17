"""Las rutas de M8 reutilizan las reglas de visibilidad del catálogo, no las copian."""

from __future__ import annotations

from melora.catalog import queries
from melora.catalog.artist_visibility import artist_visible_sql, track_on_album_page_sql
from melora.interfaces.http import listen_visibility
from melora.interfaces.http.local_track_search import (
    NOT_MERGED_CONDITION_SQL,
    ON_YOUR_SERVER_CONDITION_SQL,
)


def test_visibilidad_de_pista_de_la_escucha_es_la_condicion_d150() -> None:
    assert ON_YOUR_SERVER_CONDITION_SQL in str(listen_visibility.TRACK_VISIBLE_TO_USER_SQL)


def test_visibilidad_de_pista_de_la_escucha_excluye_las_fusionadas() -> None:
    assert "t.merged_into_id IS NULL" in str(listen_visibility.TRACK_VISIBLE_TO_USER_SQL)


def test_visibilidad_de_artista_de_la_escucha_es_la_regla_unica() -> None:
    assert artist_visible_sql("a") in str(listen_visibility.ARTIST_VISIBLE_SQL)


def test_el_estante_pide_solo_artistas_visibles() -> None:
    assert artist_visible_sql("a") in str(queries._SELECT_VISIBLE_ARTISTS_SQL)


def test_anadir_a_playlist_reutiliza_los_fragmentos_y_no_toca_el_de_la_escucha() -> None:
    sql = str(listen_visibility.TRACK_ADDABLE_TO_PLAYLIST_SQL)

    assert NOT_MERGED_CONDITION_SQL in sql
    assert ON_YOUR_SERVER_CONDITION_SQL in sql
    assert track_on_album_page_sql("t.id") in sql
    assert "FROM playlist_item" in sql
    assert "FROM listen" in sql
    # La ingesta de `listen` sigue exigiendo audio o solicitud propia (H1 de M8).
    assert "album_track" not in str(listen_visibility.TRACK_VISIBLE_TO_USER_SQL)


def test_la_clausula_de_album_es_la_misma_que_la_del_artista() -> None:
    assert track_on_album_page_sql("vtb.track_id") in artist_visible_sql("a")


def test_anadir_a_playlist_acepta_lo_ya_likeado_por_el_usuario() -> None:
    assert "FROM track_like" in str(listen_visibility.TRACK_ADDABLE_TO_PLAYLIST_SQL)
    # La ingesta de `listen` no gana la clausula (H1 de M8).
    assert "track_like" not in str(listen_visibility.TRACK_VISIBLE_TO_USER_SQL)
