"""Tope por artista al crecer un mix por el final (M23b): función pura de `mix_publisher_store`."""

from __future__ import annotations

import uuid

from melora.personalization.mix_publisher_store import apply_artist_cap

ARTIST_A = uuid.uuid4()
ARTIST_B = uuid.uuid4()


def _tracks(count: int) -> list[uuid.UUID]:
    return [uuid.uuid4() for _ in range(count)]


def test_cuenta_lo_ya_publicado_y_lo_que_va_aceptando() -> None:
    present = _tracks(2)
    candidates = _tracks(3)
    artist_of = {**dict.fromkeys(present, ARTIST_A), candidates[0]: ARTIST_A, candidates[1]: ARTIST_A, candidates[2]: ARTIST_B}

    assert apply_artist_cap(candidates, present, artist_of, 3) == [candidates[0], candidates[2]]


def test_el_tope_se_aplica_dentro_de_las_propias_candidatas() -> None:
    candidates = _tracks(4)
    artist_of = dict.fromkeys(candidates, ARTIST_A)

    assert apply_artist_cap(candidates, [], artist_of, 2) == candidates[:2]


def test_una_pista_sin_artista_no_cuenta_para_ningun_tope() -> None:
    present = _tracks(5)
    candidates = _tracks(3)
    artist_of = dict.fromkeys(present + candidates)

    assert apply_artist_cap(candidates, present, artist_of, 2) == candidates
