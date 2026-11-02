"""Selección pura de las Quick picks (M23b S13a)."""

from __future__ import annotations

import uuid

from melora.personalization.quick_picks import QUICK_PICKS_MIN, QUICK_PICKS_SIZE, select_quick_picks


def _world(artists: int, per_artist: int):
    """Una cola de Daily con `artists` artistas de `per_artist` pistas, todas con `track_id`."""
    keys = [(f"a{a}", f"t{t}") for t in range(per_artist) for a in range(artists)]
    return keys, {key: uuid.uuid4() for key in keys}


def test_con_audio_primero() -> None:
    keys, ids = _world(6, 3)
    audio = {ids[key] for key in keys[-QUICK_PICKS_SIZE:]}

    picks = select_quick_picks([keys], ids, audio, set(), ())

    assert len(picks) == QUICK_PICKS_SIZE
    assert set(picks) == audio


def test_sin_audio_completa_cuando_faltan() -> None:
    keys, ids = _world(6, 3)
    audio = {ids[keys[0]], ids[keys[1]]}

    picks = select_quick_picks([keys], ids, audio, set(), ())

    assert set(picks[:2]) == audio
    assert len(picks) == QUICK_PICKS_SIZE


def test_no_repite_lo_publicado_mientras_queden_diez() -> None:
    keys, ids = _world(8, 3)  # 24 pistas
    published = {ids[key] for key in keys[:10]}

    picks = select_quick_picks([keys], ids, set(), published, ())

    assert len(picks) == QUICK_PICKS_SIZE
    assert not set(picks) & published


def test_admite_lo_publicado_si_no_quedan_diez_sin_repetir() -> None:
    keys, ids = _world(6, 3)  # 18 pistas
    published = {ids[key] for key in keys[:10]}  # quedan 8 sin repetir

    picks = select_quick_picks([keys], ids, set(), published, ())

    assert len(picks) == QUICK_PICKS_SIZE
    assert set(picks) & published


def test_la_anterior_va_al_final_de_la_cola_de_su_artista() -> None:
    keys = [("a", "t0"), ("a", "t1"), ("b", "t0"), ("b", "t1")] + [(f"c{n}", "t0") for n in range(8)]
    ids = {key: uuid.uuid4() for key in keys}

    picks = select_quick_picks([keys], ids, set(), set(), (ids[("a", "t0")],))

    assert picks[0] == ids[("a", "t1")]
    assert ids[("a", "t0")] not in picks  # la primera vuelta ya llena las 10


def test_tope_por_artista() -> None:
    keys = [("solo", f"t{n}") for n in range(8)] + [(f"b{n}", "t0") for n in range(3)]
    ids = {key: uuid.uuid4() for key in keys}

    picks = select_quick_picks([keys], ids, set(), set(), ())

    from_solo = [ids[key] for key in keys if key[0] == "solo" and ids[key] in picks]
    assert len(from_solo) == 3
    assert len(picks) == 6


def test_menos_de_cuatro_da_vacio() -> None:
    keys, ids = _world(QUICK_PICKS_MIN - 1, 1)

    assert select_quick_picks([keys], ids, set(), set(), ()) == ()


def test_solo_las_que_tienen_track_id() -> None:
    keys, ids = _world(6, 3)
    without_id = keys[:8]
    for key in without_id:
        del ids[key]

    picks = select_quick_picks([keys], ids, set(), set(), ())

    assert set(picks) <= set(ids.values())
    assert len(picks) == QUICK_PICKS_SIZE
