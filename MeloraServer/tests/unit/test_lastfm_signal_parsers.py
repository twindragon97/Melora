"""M23a S3: parsers puros de Last.fm con las formas literales de R8 (sin red ni base)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind
from melora.providers.lastfm_signal_parsers import (
    TOP_TAGS_KEPT,
    parse_artist_top_tracks,
    parse_loved_tracks,
    parse_recent_tracks,
    parse_similar_artists,
    parse_top_artists,
    parse_top_tags,
    parse_tag_top_tracks,
    parse_top_tracks,
    parse_track_duration,
)


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        ("215000", 215),
        ("215499", 215),
        ("215500", 216),
        (215000, 215),
        ("499", None),  # redondea a 0 s: desconocida
        ("0", None),
        ("", None),
        (None, None),
        ("abc", None),
        ("-5000", None),
        ("21.5", None),
        ("86400000", 86400),
        ("86401000", None),  # más de 24 h
        ("99999999999999999999", None),
        (True, None),
        ({"x": 1}, None),
    ],
)
def test_parse_track_duration_milisegundos_a_segundos(duration: object, expected: int | None) -> None:
    assert parse_track_duration({"track": {"name": "x", "duration": duration}}) == expected


def test_parse_track_duration_entero_de_400_digitos_es_none_sin_lanzar() -> None:
    # A-B1: `int / 1000` lanza OverflowError a partir de 309 dígitos.
    assert parse_track_duration({"track": {"name": "x", "duration": 10**399}}) is None
    assert parse_track_duration({"track": {"name": "x", "duration": "9" * 400}}) is None


def test_parse_track_duration_ausente_es_none() -> None:
    assert parse_track_duration({"track": {"name": "x"}}) is None


@pytest.mark.parametrize("body", [{}, [], None, "x", {"track": None}, {"track": []}, {"track": "x"}])
def test_parse_track_duration_sin_track_es_malformed(body: object) -> None:
    with pytest.raises(LastFmReadError) as raised:
        parse_track_duration(body)
    assert raised.value.kind is LastFmReadErrorKind.MALFORMED

_IMAGES = [{"size": "small", "#text": ""}]


def _top_artist(name: str = "Avantasia", **over: object) -> dict:
    row = {
        "streamable": "0",
        "image": _IMAGES,
        "mbid": "abc",
        "url": "https://x",
        "playcount": "42",
        "@attr": {"rank": "1"},
        "name": name,
    }
    row.update(over)
    return row


def _top_artists_body(artists: object) -> dict:
    return {
        "topartists": {
            "artist": artists,
            "@attr": {"user": "u", "totalPages": "3", "page": "1", "total": "21", "perPage": "10"},
        }
    }


def _top_track(**over: object) -> dict:
    row = {
        "streamable": {"fulltrack": "0", "#text": "0"},
        "mbid": "m",
        "name": "Dr. Feelgood",
        "image": _IMAGES,
        "artist": {"url": "u", "name": "Motley Crue", "mbid": "m"},
        "url": "u",
        "duration": "300",
        "@attr": {"rank": "2"},
        "playcount": "7",
    }
    row.update(over)
    return row


def _recent(**over: object) -> dict:
    row = {
        "artist": {"mbid": "m", "#text": "AC/DC"},
        "streamable": "0",
        "image": _IMAGES,
        "mbid": "m",
        "album": {"mbid": "", "#text": "Back in Black"},
        "name": "Hells Bells",
        "url": "u",
        "date": {"uts": "1700000000", "#text": "14 Nov 2023"},
    }
    row.update(over)
    return row


def _loved(**over: object) -> dict:
    row = {
        "artist": {"url": "u", "name": "Led Zeppelin", "mbid": "m"},
        "date": {"uts": "1700000000", "#text": "x"},
        "mbid": "m",
        "url": "u",
        "name": "Kashmir",
        "image": _IMAGES,
        "streamable": {"fulltrack": "0", "#text": "0"},
    }
    row.update(over)
    return row


def _similar(**over: object) -> dict:
    row = {"name": "Sonata Arctica", "mbid": "m", "match": "0.85", "url": "u", "image": _IMAGES, "streamable": "0"}
    row.update(over)
    return row


def _malformed(call, body: object) -> None:
    with pytest.raises(LastFmReadError) as caught:
        call(body)
    assert caught.value.kind is LastFmReadErrorKind.MALFORMED


def test_top_artists_forma_real_con_totales_y_claves() -> None:
    page = parse_top_artists(_top_artists_body([_top_artist(), _top_artist("AC/DC", playcount="5")]))
    assert page.total == 21
    assert page.total_pages == 3
    assert page.dropped == 0
    first, second = page.rows
    assert (first.artist_name, first.artist_key, first.playcount, first.rank) == (
        "Avantasia",
        "avantasia",
        42,
        1,
    )
    assert second.artist_key == "ac/dc"


def test_top_artists_objeto_suelto_da_una_fila() -> None:
    page = parse_top_artists(_top_artists_body(_top_artist()))
    assert [row.artist_name for row in page.rows] == ["Avantasia"]


def test_top_artists_playcount_no_numerico_descarta_esa_fila() -> None:
    page = parse_top_artists(_top_artists_body([_top_artist(playcount="mucho"), _top_artist("AC/DC")]))
    assert [row.artist_name for row in page.rows] == ["AC/DC"]
    assert page.dropped == 1


def test_top_artists_fila_sin_nombre_se_descarta() -> None:
    page = parse_top_artists(_top_artists_body([_top_artist(name="  "), _top_artist()]))
    assert len(page.rows) == 1
    assert page.dropped == 1


def test_top_artists_contenedor_sin_elementos_es_vacio() -> None:
    for empty in ({"@attr": {"total": "0"}}, {"artist": [], "@attr": {"total": "0", "totalPages": "0"}}):
        page = parse_top_artists({"topartists": empty})
        assert page.rows == ()
        assert page.total == 0


def test_top_tracks_artista_con_name_y_numeros_como_cadena() -> None:
    page = parse_top_tracks({"toptracks": {"track": [_top_track()], "@attr": {"total": "1", "totalPages": "1"}}})
    (row,) = page.rows
    assert (row.artist_key, row.title_key, row.playcount, row.rank) == ("motley crue", "dr. feelgood", 7, 2)
    assert row.event_at is None
    assert page.total == 1


def test_top_tracks_objeto_suelto_y_playcount_malo() -> None:
    assert len(parse_top_tracks({"toptracks": {"track": _top_track()}}).rows) == 1
    page = parse_top_tracks({"toptracks": {"track": [_top_track(playcount="x"), _top_track()]}})
    assert len(page.rows) == 1
    assert page.dropped == 1


def test_recent_artista_con_texto_y_fecha_utc() -> None:
    page = parse_recent_tracks({"recenttracks": {"track": [_recent()], "@attr": {"total": "250", "totalPages": "2"}}})
    (row,) = page.rows
    assert (row.artist_name, row.artist_key, row.title_key) == ("AC/DC", "ac/dc", "hells bells")
    assert row.event_at == datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)
    assert page.total == 250


def test_recent_ignora_nowplaying_y_filas_sin_fecha() -> None:
    playing = _recent(**{"@attr": {"nowplaying": "true"}})
    del playing["date"]
    undated = _recent()
    del undated["date"]
    page = parse_recent_tracks({"recenttracks": {"track": [playing, undated, _recent()]}})
    assert len(page.rows) == 1
    assert page.dropped == 1  # la pista que suena se omite sin contarla


def test_recent_objeto_suelto() -> None:
    assert len(parse_recent_tracks({"recenttracks": {"track": _recent()}}).rows) == 1


def test_loved_forma_real_y_fecha() -> None:
    page = parse_loved_tracks({"lovedtracks": {"track": [_loved()], "@attr": {"total": "1", "totalPages": "1"}}})
    (row,) = page.rows
    assert (row.artist_key, row.title_key) == ("led zeppelin", "kashmir")
    assert row.event_at == datetime.fromtimestamp(1700000000, UTC)
    assert row.playcount is None


def test_loved_objeto_suelto_y_vacio() -> None:
    assert len(parse_loved_tracks({"lovedtracks": {"track": _loved()}}).rows) == 1
    assert parse_loved_tracks({"lovedtracks": {"@attr": {"total": "0"}}}).rows == ()


def test_similar_lee_match_y_artista_consultado() -> None:
    body = {"similarartists": {"artist": [_similar()], "@attr": {"artist": "Avantasia"}}}
    page = parse_similar_artists(body)
    (row,) = page.rows
    assert (row.similar_key, row.match) == ("sonata arctica", 0.85)
    assert page.queried_artist == "Avantasia"


def test_similar_match_fuera_de_rango_descarta_solo_esa_fila() -> None:
    body = {"similarartists": {"artist": [_similar(match="1.5"), _similar(match="-0.1"), _similar(match="x"), _similar()]}}
    page = parse_similar_artists(body)
    assert len(page.rows) == 1
    assert page.dropped == 3
    assert page.queried_artist is None


def test_similar_limites_incluidos_y_objeto_suelto() -> None:
    body = {"similarartists": {"artist": [_similar(match="0"), _similar(match="1")]}}
    assert [row.match for row in parse_similar_artists(body).rows] == [0.0, 1.0]
    assert len(parse_similar_artists({"similarartists": {"artist": _similar()}}).rows) == 1


def test_top_tags_cuenta_entera_y_recorta_a_diez() -> None:
    tags = [{"count": 100 - i, "name": f"Tag {i}", "url": "u"} for i in range(15)]
    page = parse_top_tags({"toptags": {"tag": tags, "@attr": {"artist": "Avantasia"}}})
    assert len(page.rows) == TOP_TAGS_KEPT
    assert page.rows[0].weight == 100
    assert page.rows[0].tag_key == "tag 0"
    assert page.queried_artist == "Avantasia"


def test_top_tags_count_no_numerico_descarta_fila_y_objeto_suelto() -> None:
    page = parse_top_tags({"toptags": {"tag": [{"count": "x", "name": "a", "url": "u"}, {"count": 1, "name": "b"}]}})
    assert [row.tag_name for row in page.rows] == ["b"]
    assert page.dropped == 1
    assert len(parse_top_tags({"toptags": {"tag": {"count": 3, "name": "rock", "url": "u"}}}).rows) == 1


PARSERS = [
    (parse_top_artists, "topartists"),
    (parse_top_tracks, "toptracks"),
    (parse_recent_tracks, "recenttracks"),
    (parse_loved_tracks, "lovedtracks"),
    (parse_similar_artists, "similarartists"),
    (parse_top_tags, "toptags"),
]


@pytest.mark.parametrize(("parse", "container"), PARSERS)
def test_sin_clave_contenedora_o_tipo_inesperado_es_malformado(parse, container) -> None:
    for body in ({}, {"otra": {}}, [], None, "x", {container: None}, {container: []}, {container: "x"}):
        _malformed(parse, body)


@pytest.mark.parametrize(("parse", "container"), PARSERS)
def test_contenedor_presente_sin_elementos_es_vacio_no_malformado(parse, container) -> None:
    assert parse({container: {}}).rows == ()


@pytest.mark.parametrize(
    ("parse", "container", "item_key"),
    [
        (parse_top_artists, "topartists", "artist"),
        (parse_top_tracks, "toptracks", "track"),
        (parse_recent_tracks, "recenttracks", "track"),
        (parse_loved_tracks, "lovedtracks", "track"),
        (parse_similar_artists, "similarartists", "artist"),
        (parse_top_tags, "toptags", "tag"),
    ],
)
def test_elementos_de_tipo_inesperado_son_malformados(parse, container, item_key) -> None:
    _malformed(parse, {container: {item_key: "texto"}})
    _malformed(parse, {container: {item_key: ["texto"]}})
    _malformed(parse, {container: {item_key: 5}})


def test_attr_con_total_no_numerico_es_malformado() -> None:
    _malformed(parse_top_artists, {"topartists": {"artist": [], "@attr": {"total": "muchos"}}})
    _malformed(parse_top_artists, {"topartists": {"artist": [], "@attr": "x"}})


# --- M23a CF1: filas hostiles y respuestas sin datos útiles ---------------------------------------------------

INT4_MAX = 2**31 - 1
_HOSTILE_NAMES = ["Av\x00antasia", "Av\ud800antasia", "A" * 900_000, "A" * 513]


@pytest.mark.parametrize("name", _HOSTILE_NAMES, ids=["nul", "surrogate", "900k", "513"])
def test_nombre_hostil_descarta_la_fila_y_no_rompe(name) -> None:
    page = parse_top_artists(_top_artists_body([_top_artist(name), _top_artist("AC/DC")]))
    assert [row.artist_name for row in page.rows] == ["AC/DC"]
    assert page.dropped == 1


def test_nombre_hostil_en_el_artista_o_titulo_de_pistas_descarta() -> None:
    bad_artist = _top_track(artist={"name": "x\x00y"})
    bad_title = _top_track(name="t" * 900_000)
    page = parse_top_tracks({"toptracks": {"track": [bad_artist, bad_title, _top_track()]}})
    assert len(page.rows) == 1
    assert page.dropped == 2


def test_clave_normalizada_demasiado_larga_descarta() -> None:
    # 100 caracteres caben en el nombre, pero NFKC ensancha cada U+FDFA a 18 y la clave pesa 3300 bytes.
    page = parse_top_artists(_top_artists_body([_top_artist("ﷺ" * 100), _top_artist()]))
    assert [row.artist_name for row in page.rows] == ["Avantasia"]


@pytest.mark.parametrize("count", [INT4_MAX + 1, 2**40, "9" * 5000, str(2**40)], ids=["int", "int40", "digits", "str40"])
def test_numero_fuera_de_int4_descarta_la_fila(count) -> None:
    page = parse_top_artists(_top_artists_body([_top_artist(playcount=count), _top_artist("AC/DC")]))
    assert [row.artist_name for row in page.rows] == ["AC/DC"]
    assert page.dropped == 1
    tags = parse_top_tags({"toptags": {"tag": [{"name": "a", "count": count}, {"name": "b", "count": 3}]}})
    assert [row.tag_name for row in tags.rows] == ["b"]


def test_numero_maximo_de_int4_se_acepta() -> None:
    assert parse_top_artists(_top_artists_body(_top_artist(playcount=INT4_MAX))).rows[0].playcount == INT4_MAX


@pytest.mark.parametrize("match", [10**400, "1" * 5000, "1e999"], ids=["int400", "digits", "exp"])
def test_match_enorme_descarta_sin_overflow(match) -> None:
    page = parse_similar_artists({"similarartists": {"artist": [_similar(match=match), _similar()]}})
    assert len(page.rows) == 1
    assert page.dropped == 1


def test_loved_sin_fecha_se_acepta_con_event_at_nulo() -> None:
    row = _loved()
    del row["date"]
    page = parse_loved_tracks({"lovedtracks": {"track": [row]}})
    assert page.dropped == 0
    assert page.rows[0].event_at is None
    assert page.rows[0].title == "Kashmir"


def test_recent_sin_fecha_sigue_descartandose() -> None:
    row = _recent()
    del row["date"]
    page = parse_recent_tracks({"recenttracks": {"track": [row, _recent()]}})
    assert len(page.rows) == 1
    assert page.dropped == 1


@pytest.mark.parametrize(
    ("parse", "body"),
    [
        (parse_top_artists, _top_artists_body([_top_artist(name=" ")])),
        (parse_top_tracks, {"toptracks": {"track": [_top_track(playcount="x")]}}),
        (parse_recent_tracks, {"recenttracks": {"track": [_recent(date=None)]}}),
        (parse_loved_tracks, {"lovedtracks": {"track": [_loved(name="")]}}),
        (parse_similar_artists, {"similarartists": {"artist": [_similar(match="85")]}}),
        (parse_top_tags, {"toptags": {"tag": [{"name": "a", "count": "x"}]}}),
    ],
)
def test_todas_las_filas_descartadas_es_malformado_no_vacio(parse, body) -> None:
    _malformed(parse, body)


def test_solo_nowplaying_no_cuenta_como_descartado() -> None:
    playing = _recent(**{"@attr": {"nowplaying": "true"}})
    del playing["date"]
    page = parse_recent_tracks({"recenttracks": {"track": [playing]}})
    assert page.rows == ()
    assert page.dropped == 0
    mixed = parse_recent_tracks({"recenttracks": {"track": [playing, _recent()]}})
    assert len(mixed.rows) == 1
    assert mixed.dropped == 0


def test_total_positivo_sin_filas_es_malformado() -> None:
    _malformed(parse_loved_tracks, {"lovedtracks": {"track": [], "@attr": {"total": "61", "totalPages": "2", "page": "1"}}})
    _malformed(parse_loved_tracks, {"lovedtracks": {"@attr": {"total": "61"}}})


def test_pagina_pedida_mas_alla_del_final_es_vacio() -> None:
    attr = {"total": "61", "totalPages": "2", "page": "3"}
    page = parse_loved_tracks({"lovedtracks": {"track": [], "@attr": attr}})
    assert page.rows == ()
    assert page.total == 61


def test_total_cero_sin_filas_es_vacio() -> None:
    attr = {"total": "0", "totalPages": "0", "page": "1"}
    assert parse_loved_tracks({"lovedtracks": {"track": [], "@attr": attr}}).rows == ()


@pytest.mark.parametrize("attr", [{"total": str(INT4_MAX + 1)}, {"total": "9" * 5000}, {"totalPages": "2147483648"}])
def test_total_o_total_pages_fuera_de_rango_es_malformado(attr) -> None:
    _malformed(parse_top_artists, {"topartists": {"artist": [_top_artist()], "@attr": attr}})


_HOSTILE_BODIES = [
    (parse_top_artists, _top_artists_body([_top_artist(name) for name in _HOSTILE_NAMES])),
    (parse_top_artists, _top_artists_body([_top_artist(playcount=2**40), _top_artist(playcount="9" * 5000)])),
    (parse_top_tracks, {"toptracks": {"track": [_top_track(playcount="9" * 5000)]}}),
    (parse_recent_tracks, {"recenttracks": {"track": [_recent(name="\x00"), _recent(date={"uts": "9" * 5000})]}}),
    (parse_loved_tracks, {"lovedtracks": {"track": [_loved(name="a\ud800")], "@attr": {"total": "9" * 5000}}}),
    (parse_similar_artists, {"similarartists": {"artist": [_similar(match=10**400)]}}),
    (parse_top_tags, {"toptags": {"tag": [{"name": "x", "count": 2**40}]}}),
    (parse_top_tags, {"toptags": {"tag": [{"name": "A" * 900_000, "count": 1}], "@attr": {"artist": "z\x00"}}}),
]


@pytest.mark.parametrize(("parse", "body"), _HOSTILE_BODIES)
def test_sonda_ningun_cuerpo_hostil_lanza_algo_que_no_sea_lastfm_read_error(parse, body) -> None:
    try:
        parse(body)
    except LastFmReadError:
        pass


def test_cf12_total_positivo_con_cero_paginas_es_malformado() -> None:
    """`total=5, totalPages=0, page=1` sin filas se contradice: no es una página vacía válida."""
    body = {"lovedtracks": {"@attr": {"total": "5", "totalPages": "0", "page": "1"}}}
    with pytest.raises(LastFmReadError) as caught:
        parse_loved_tracks(body)
    assert caught.value.kind is LastFmReadErrorKind.MALFORMED


def _artist_top(name: str = "Believe", rank: object = "1", **over: object) -> dict:
    row: dict = {"name": name, "artist": {"name": "Cher"}, "@attr": {"rank": rank}}
    row.update(over)
    return row


def _tag_top(name: str = "Believe", rank: object = "1", duration: object = "215", **over: object) -> dict:
    row: dict = {"name": name, "duration": duration, "artist": {"name": "Cher"}, "@attr": {"rank": rank}}
    row.update(over)
    return row


def _artist_top_body(tracks: object) -> dict:
    return {"toptracks": {"track": tracks, "@attr": {"artist": "Cher"}}}


def _tag_top_body(tracks: object) -> dict:
    return {"tracks": {"track": tracks, "@attr": {"tag": "pop"}}}


def test_artist_top_tracks_forma_normal() -> None:
    page = parse_artist_top_tracks(_artist_top_body([_artist_top("Believe", "1"), _artist_top("Strong Enough", "2")]))
    assert [(row.title, row.rank) for row in page.rows] == [("Believe", 1), ("Strong Enough", 2)]
    assert page.rows[0].title_key
    assert page.queried_artist == "Cher"
    assert page.dropped == 0


def test_artist_top_tracks_la_fila_de_otro_artista_se_queda() -> None:
    page = parse_artist_top_tracks(_artist_top_body([_artist_top(artist={"name": "Otro"})]))
    assert len(page.rows) == 1


def test_artist_top_tracks_vacio_sin_contenedor_y_objeto_suelto() -> None:
    assert parse_artist_top_tracks({"toptracks": {"@attr": {"artist": "Cher"}}}).rows == ()
    assert parse_artist_top_tracks(_artist_top_body([])).rows == ()
    assert len(parse_artist_top_tracks(_artist_top_body(_artist_top())).rows) == 1
    _malformed(parse_artist_top_tracks, {})
    _malformed(parse_artist_top_tracks, [])


@pytest.mark.parametrize("rank", ["0", "", "x", None, "-1"])
def test_artist_top_tracks_sin_rank_valido_mayor_que_cero_se_descarta(rank: object) -> None:
    page = parse_artist_top_tracks(_artist_top_body([_artist_top("Believe", "1"), _artist_top("Mala", rank)]))
    assert [row.title for row in page.rows] == ["Believe"]
    assert page.dropped == 1


def test_artist_top_tracks_sin_nombre_se_descarta_y_todas_descartadas_es_malformado() -> None:
    page = parse_artist_top_tracks(_artist_top_body([_artist_top(), _artist_top(name="")]))
    assert len(page.rows) == 1
    assert page.dropped == 1
    _malformed(parse_artist_top_tracks, _artist_top_body([_artist_top(name=""), _artist_top(rank="0")]))


def test_tag_top_tracks_forma_normal() -> None:
    page = parse_tag_top_tracks(_tag_top_body([_tag_top("Believe", "1", "215")]))
    row = page.rows[0]
    assert (row.artist_name, row.title, row.rank, row.duration_s) == ("Cher", "Believe", 1, 215)
    assert row.artist_key
    assert row.title_key
    assert page.queried_tag == "pop"
    assert page.dropped == 0


def test_tag_top_tracks_vacio_sin_contenedor_y_objeto_suelto() -> None:
    assert parse_tag_top_tracks({"tracks": {"@attr": {"tag": "pop"}}}).rows == ()
    assert parse_tag_top_tracks(_tag_top_body([])).rows == ()
    assert len(parse_tag_top_tracks(_tag_top_body(_tag_top())).rows) == 1
    _malformed(parse_tag_top_tracks, {})
    _malformed(parse_tag_top_tracks, {"toptracks": {}})


def test_tag_top_tracks_filas_sin_rank_sin_nombre_o_sin_artista_se_descartan() -> None:
    bad = [_tag_top(rank="0"), _tag_top(name=""), _tag_top(artist={})]
    page = parse_tag_top_tracks(_tag_top_body([_tag_top(), *bad]))
    assert len(page.rows) == 1
    assert page.dropped == 3
    _malformed(parse_tag_top_tracks, _tag_top_body(bad))


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        ("215", 215),
        ("3600", 3600),
        ("3601", None),
        ("0", None),
        ("", None),
        ("abc", None),
        (None, None),
        ("215000", None),
    ],
)
def test_tag_top_tracks_duracion_en_segundos_o_none(duration: object, expected: int | None) -> None:
    page = parse_tag_top_tracks(_tag_top_body([_tag_top(duration=duration)]))
    assert page.rows[0].duration_s == expected
