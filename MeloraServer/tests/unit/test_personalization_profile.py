"""Perfil puro."""

from __future__ import annotations

from melora.personalization.profile import build_profile


def _profile(**overrides):
    args = dict(
        use_listening_history=True,
        artist_names={},
        lastfm_overall={},
        lastfm_month={},
        lastfm_recent_30d={},
        local_listens={},
        loved=set(),
        likes=set(),
        followed=set(),
        top_track_playcounts={},
        recent_track_plays={},
        listen_playcounts={},
    )
    args.update(overrides)
    return build_profile(**args)


def test_orden_por_peso_corte_y_desempate_por_clave() -> None:
    overall = {f"a{i:02d}": 100 for i in range(30)}
    overall["z"] = 500
    profile = _profile(lastfm_overall=overall)
    keys = [seed.artist_key for seed in profile.seeds]
    assert len(keys) == 25
    assert keys[0] == "z"
    assert keys[1:] == [f"a{i:02d}" for i in range(24)]


def test_seed_count_configurable() -> None:
    profile = _profile(lastfm_overall={"a": 3, "b": 2, "c": 1}, seed_count=2)
    assert [s.artist_key for s in profile.seeds] == ["a", "b"]


def test_peso_cero_no_es_semilla() -> None:
    profile = _profile(lastfm_overall={"a": 0, "b": 4}, lastfm_month={"c": 0})
    assert [s.artist_key for s in profile.seeds] == ["b"]


def test_artista_solo_local_es_semilla_que_tambien_expande() -> None:
    profile = _profile(
        local_listens={"loc": 9}, lastfm_overall={"fm": 2}, artist_names={"loc": "Local"}
    )
    by_key = {s.artist_key: s for s in profile.seeds}
    assert by_key["loc"].can_expand is True
    assert by_key["loc"].name == "Local"
    assert by_key["fm"].can_expand is True


def test_semilla_solo_de_likes_o_seguidos_tambien_expande() -> None:
    profile = _profile(likes={("liked", "t")}, followed={"fol"})
    assert {s.artist_key: s.can_expand for s in profile.seeds} == {"liked": True, "fol": True}


def test_interruptor_apagado_quita_al_artista_solo_local() -> None:
    profile = _profile(use_listening_history=False, local_listens={"loc": 9}, lastfm_overall={"fm": 2})
    assert [s.artist_key for s in profile.seeds] == ["fm"]


def test_interruptor_apagado_no_cuenta_listen_en_peso_conocidas_ni_familiaridad() -> None:
    kwargs = dict(
        local_listens={"a": 50},
        lastfm_overall={"a": 5},
        listen_playcounts={("a", "t"): 50, ("a", "solo_listen"): 7},
    )
    on = _profile(use_listening_history=True, **kwargs)
    off = _profile(use_listening_history=False, **kwargs)
    assert on.seeds[0].weight == 50
    assert off.seeds[0].weight == 5
    assert ("a", "solo_listen") in on.known_tracks
    assert ("a", "solo_listen") not in off.known_tracks
    assert on.familiarity("a", "t") == 50
    assert off.familiarity("a", "t") == 0


def test_likes_y_seguidos_cuentan_con_el_interruptor_apagado() -> None:
    profile = _profile(use_listening_history=False, likes={("a", "t")}, followed={"b"})
    assert {s.artist_key for s in profile.seeds} == {"a", "b"}
    assert ("a", "t") in profile.known_tracks


def test_union_de_conocidas_no_duplica() -> None:
    track = ("a", "t")
    profile = _profile(
        top_track_playcounts={track: 3},
        loved={track},
        recent_track_plays={track: 1},
        likes={track},
        listen_playcounts={track: 2},
    )
    assert profile.known_tracks == frozenset({track})


def test_familiaridad_es_max_y_no_suma() -> None:
    track = ("a", "t")
    profile = _profile(
        top_track_playcounts={track: 10},
        recent_track_plays={track: 4},
        listen_playcounts={track: 7},
    )
    assert profile.familiarity(*track) == 10


def test_familiaridad_de_desconocida_es_cero() -> None:
    assert _profile().familiarity("x", "y") == 0
