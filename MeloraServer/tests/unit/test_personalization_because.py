"""Selección pura de «Because you played X» (M23b S13b)."""

from __future__ import annotations

import uuid

from melora.personalization.because import (
    BECAUSE_ALBUMS,
    CatalogAlbum,
    choose_seed,
    select_albums,
)
from melora.personalization.profile import Seed


def _seed(key: str) -> Seed:
    return Seed(key, key.title(), 10, True)


def _album(artist_key: str, release_type: str = "album") -> CatalogAlbum:
    return CatalogAlbum(uuid.uuid4(), artist_key, release_type)


SIMILAR = {"x": {"a": 0.9, "b": 0.5, "low": 0.1}, "y": {"a": 0.8}}


def test_x_es_el_de_mas_escuchas_entre_los_que_tienen_grafo() -> None:
    seeds = [_seed("x"), _seed("y"), _seed("sin_grafo")]
    plays = {"x": 5, "y": 9, "sin_grafo": 100}

    assert choose_seed(seeds, SIMILAR, plays).artist_key == "y"


def test_no_se_repite_x_si_hay_otro() -> None:
    seeds = [_seed("x"), _seed("y")]
    plays = {"x": 9, "y": 2}

    assert choose_seed(seeds, SIMILAR, plays, previous_seed_key="x").artist_key == "y"


def test_se_repite_x_si_es_el_unico() -> None:
    assert choose_seed([_seed("x")], SIMILAR, {"x": 3}, previous_seed_key="x").artist_key == "x"


def test_sin_escuchas_o_sin_grafo_no_hay_semilla() -> None:
    assert choose_seed([_seed("x")], SIMILAR, {}) is None
    assert choose_seed([_seed("z")], SIMILAR, {"z": 4}) is None


def test_el_suelo_de_match_deja_fuera_a_los_similares_flojos() -> None:
    albums = [_album("x"), _album("x", "single"), _album("low"), _album("low", "single")]

    assert select_albums("x", SIMILAR, albums) == ()


def test_tres_albumes_de_al_menos_dos_artistas_x_primero() -> None:
    x, a, b = _album("x"), _album("a"), _album("b")
    extra = _album("x", "single")

    assert select_albums("x", SIMILAR, [extra, b, a, x]) == (x.album_id, a.album_id, b.album_id)


def test_completa_con_mas_albumes_de_los_mismos_artistas() -> None:
    x1, x2, a1 = _album("x"), _album("x", "ep"), _album("a")

    chosen = select_albums("x", SIMILAR, [x2, x1, a1])

    assert chosen == (x1.album_id, a1.album_id, x2.album_id)
    assert len(chosen) == BECAUSE_ALBUMS


def test_por_debajo_del_minimo_de_albumes_es_vacio() -> None:
    assert select_albums("x", SIMILAR, [_album("x"), _album("a")]) == ()


def test_tres_albumes_de_un_solo_artista_es_vacio() -> None:
    assert select_albums("x", SIMILAR, [_album("x"), _album("x"), _album("x", "ep")]) == ()


def test_con_el_interruptor_apagado_listen_no_cuenta() -> None:
    # El llamador pasa sólo las escuchas de Last.fm cuando el interruptor está apagado: sin ellas, no hay X.
    lastfm_only: dict[str, int] = {}
    assert choose_seed([_seed("x")], SIMILAR, lastfm_only) is None
