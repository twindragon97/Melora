"""Saneo de los valores externos de ListenBrainz y MusicBrainz antes de que lleguen a una escritura."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import DataError, DBAPIError

from melora.catalog.normalization import normalize_name
from melora.listenbrainz.graph_writer import ClaimedArtist
from melora.personalization.graph_provider_access import (
    ARTIST_TOP_TRACKS,
    LISTENBRAINZ,
    GraphProviderAccess,
)
from melora.providers.listenbrainz import (
    MAX_EXTERNAL_TEXT_LENGTH,
    MAX_INTEGER_COLUMN,
    MAX_RECORDING_LENGTH_MS,
    ListenBrainzStatus,
    TopRecording,
    TopRecordingsResult,
    _clean_text,
    _parse_artist_tags,
    _parse_recording_metadata,
    _parse_similar_artists,
    _parse_top_recordings,
)
from melora.worker.listenbrainz_reader import ListenBrainzArtistReader

MBID = "11111111-1111-1111-1111-111111111111"


def _body(value: object) -> bytes:
    return json.dumps(value).encode()


def test_similares_quita_nul_y_control_y_salta_el_nombre_que_supera_la_longitud() -> None:
    long_name = "x" * (MAX_EXTERNAL_TEXT_LENGTH + 100)
    exact_name = "y" * MAX_EXTERNAL_TEXT_LENGTH
    parsed = _parse_similar_artists(
        _body(
            [
                {"artist_mbid": "a", "name": "Pink\u0000 Floyd\u0007", "score": 2},
                {"artist_mbid": "b", "name": long_name, "score": 1},
                {"artist_mbid": "c", "name": exact_name, "score": 1},
            ]
        )
    )
    assert parsed is not None
    assert [(item.mbid, item.name) for item in parsed] == [("a", "Pink Floyd"), ("c", exact_name)]


def test_el_espacio_de_control_pasa_a_espacio_y_la_clave_normalizada_no_cambia() -> None:
    for raw in ("Pink\nFloyd", "Pink\tFloyd", "Pink\r\nFloyd", "Pink\x1fFloyd", "Pink\x85Floyd", "AC/DC", "Beyoncé"):
        cleaned = _clean_text(raw)
        assert cleaned is not None
        assert normalize_name(cleaned) == normalize_name(raw)
    assert normalize_name(_clean_text("Pink\nFloyd") or "") == "pink floyd"


def test_un_texto_que_supera_el_tope_se_descarta_en_vez_de_cortarse() -> None:
    assert _clean_text("x" * (MAX_EXTERNAL_TEXT_LENGTH + 1)) is None
    assert _clean_text("x" * MAX_EXTERNAL_TEXT_LENGTH) == "x" * MAX_EXTERNAL_TEXT_LENGTH


@pytest.mark.parametrize(
    "raw",
    [
        "\u0641\u0627\u0631\u0633\u0649\u200c\u0646\u0627\u0645",
        "Soft\u00adhyphen",
        "Left\u200eRight",
        "Zero\u200bWidth",
        "\ufeffBom",
        "Word\u2060Joiner",
        "Bandera \U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f",
    ],
    ids=["zwnj", "soft_hyphen", "lrm", "zwsp", "bom", "word_joiner", "bandera_subdivision"],
)
def test_los_caracteres_de_formato_no_cambian_la_clave_normalizada_del_catalogo(raw: str) -> None:
    cleaned = _clean_text(raw)
    assert cleaned is not None
    assert normalize_name(cleaned) == normalize_name(raw)


def test_los_controles_bidi_de_anulacion_y_aislamiento_se_quitan() -> None:
    assert _clean_text("Ab\u202ec\u2066d\u2069e\u202a") == "Abcde"


def test_se_conserva_el_zwj_y_se_normaliza_a_nfc() -> None:
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    assert _clean_text(family) == family
    assert _clean_text("Cafe\u0301") == "Caf\u00e9"


def test_similares_salta_el_vecino_cuyo_nombre_queda_vacio_y_devuelve_los_demas() -> None:
    parsed = _parse_similar_artists(
        _body(
            [
                {"artist_mbid": "a", "name": "\u0000\u0001", "score": 5},
                {"artist_mbid": "b", "name": "Ok", "score": 2},
            ]
        )
    )
    assert parsed is not None
    assert [(item.mbid, item.name, item.score) for item in parsed] == [("b", "Ok", 0.4)]


def test_similares_normaliza_con_el_maximo_de_todos_incluso_del_que_se_salta() -> None:
    parsed = _parse_similar_artists(
        _body(
            [
                {"artist_mbid": "a", "name": "\u0000", "score": 10},
                {"artist_mbid": "b", "name": "Ok", "score": 5},
            ]
        )
    )
    assert parsed is not None
    assert [(item.mbid, item.score) for item in parsed] == [("b", 0.5)]


def test_similares_con_vecinos_todos_descartados_es_forma_inesperada_y_sin_vecinos_es_vacio() -> None:
    assert _parse_similar_artists(_body([{"artist_mbid": "a", "name": "\u0000", "score": 1}])) is None
    assert _parse_similar_artists(_body([])) == ()


def test_similares_con_un_score_entero_enorme_es_forma_inesperada_sin_lanzar() -> None:
    body = b'[{"artist_mbid": "a", "name": "Ok", "score": 1' + b"0" * 400 + b"}]"
    assert _parse_similar_artists(body) is None


def test_un_sustituto_suelto_no_pasa() -> None:
    parsed = _parse_similar_artists(b'[{"artist_mbid": "a", "name": "Ab\\ud800c", "score": 1}]')
    assert parsed is not None
    assert parsed[0].name == "Abc"


def test_top_sanea_el_titulo_y_descarta_la_duracion_absurda_o_vacia_la_fila() -> None:
    items = [
        {"recording_mbid": MBID, "recording_name": "So\u0000ng", "length": MAX_RECORDING_LENGTH_MS + 1},
        {"recording_mbid": "22222222-2222-2222-2222-222222222222", "recording_name": "\u0000", "length": 5},
        {"recording_mbid": "33333333-3333-3333-3333-333333333333", "recording_name": "Ok", "length": 10**15},
    ]
    parsed = _parse_top_recordings(_body(items), 10)
    assert parsed is not None
    assert [(r.title, r.length_ms, r.rank) for r in parsed] == [("Song", None, 1), ("Ok", None, 2)]


def test_etiquetas_sanean_nombre_y_acotan_los_votos() -> None:
    parsed = _parse_artist_tags(
        _body({"tags": [{"name": "ro\u0000ck", "count": 10**30}, {"name": "\u0000", "count": 3}]})
    )
    assert parsed is not None
    assert [(t.name, t.count) for t in parsed] == [("rock", MAX_INTEGER_COLUMN)]


def test_metadatos_sanean_titulo_y_artista_y_el_artista_vacio_es_none() -> None:
    document = {
        MBID: {"recording": {"name": "Ti\u0000tle", "length": 10**15}, "artist": {"name": "Ar\u0000t"}},
        "22222222-2222-2222-2222-222222222222": {
            "recording": {"name": "Otra"},
            "artist": {"name": "\u0000"},
        },
    }
    parsed = _parse_recording_metadata(_body(document), {MBID, "22222222-2222-2222-2222-222222222222"})
    assert parsed is not None
    assert [(r.title, r.artist_name, r.length_ms) for r in parsed] == [("Title", "Art", None), ("Otra", None, None)]


class _Provider:
    async def similar_artists(self, artist_mbid: str):
        raise AssertionError

    async def artist_tags(self, artist_mbid: str):
        raise AssertionError

    async def top_recordings(self, artist_mbid: str, *, token: str | None, limit: int) -> TopRecordingsResult:
        return TopRecordingsResult(ListenBrainzStatus.OK, (TopRecording(MBID, "Song", None, 1),))


class _Store:
    async def claim(self, kind: str, *, lease: timedelta) -> ClaimedArtist | None:
        if self.claimed:
            return None
        self.claimed = True
        return ClaimedArtist("artista", MBID)

    async def defer(self, kind: str, artist_key: str, *, mbid: str, lease: timedelta) -> None:
        self.deferred.append((kind, artist_key, lease))

    def __init__(self, error: DBAPIError) -> None:
        self.deferred = []
        self.claimed = False
        self.error = error

    async def record_top_tracks(self, *args, **kwargs) -> bool:
        raise self.error


class _Health:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, str]] = []

    async def record_success(self, capability: str) -> None:
        self.events.append(("success", capability, ""))

    async def record_failure(self, capability: str, reason: str) -> None:
        self.events.append(("failure", capability, reason))


class _Orig(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__("error de la base")
        self.sqlstate = sqlstate


def _access() -> GraphProviderAccess:
    return GraphProviderAccess(fetchable={ARTIST_TOP_TRACKS: (LISTENBRAINZ,)}, readable={}, has_readable_rows={})


async def test_un_error_de_integridad_de_la_escritura_no_se_traga() -> None:
    store = _Store(DBAPIError("INSERT", {}, _Orig("23505")))
    reader = ListenBrainzArtistReader(provider=_Provider(), store=store, health=_Health())

    with pytest.raises(DBAPIError) as raised:
        await reader.run_turn(_access(), token="token-de-prueba")

    assert raised.value.orig.sqlstate == "23505"
    assert store.deferred == []


async def test_un_error_de_datos_que_no_viene_de_valores_externos_se_relanza() -> None:
    store = _Store(DBAPIError("INSERT", {}, _Orig("22P02")))
    reader = ListenBrainzArtistReader(provider=_Provider(), store=store, health=_Health())

    with pytest.raises(DBAPIError) as raised:
        await reader.run_turn(_access(), token="token-de-prueba")

    assert raised.value.orig.sqlstate == "22P02"
    assert store.deferred == []


async def test_un_error_sin_sqlstate_se_relanza() -> None:
    store = _Store(DataError("INSERT", {}, Exception("sin sqlstate")))
    reader = ListenBrainzArtistReader(provider=_Provider(), store=store, health=_Health())

    with pytest.raises(DataError):
        await reader.run_turn(_access(), token="token-de-prueba")

    assert store.deferred == []


async def test_un_data_error_de_la_escritura_se_trata_como_malformed_y_el_turno_no_aborta(
    caplog: pytest.LogCaptureFixture,
) -> None:
    access = _access()
    store, health = _Store(DBAPIError("INSERT", {}, _Orig("22021"))), _Health()
    reader = ListenBrainzArtistReader(
        provider=_Provider(), store=store, health=health, clock=lambda: datetime(2026, 1, 1, tzinfo=UTC)
    )

    with caplog.at_level("WARNING", logger="melora.worker.listenbrainz_reader"):
        turn = await reader.run_turn(access, token="token-de-prueba")

    assert "listenbrainz.write_data_error capability=artist_top_tracks sqlstate=" in caplog.text
    assert "Song" not in caplog.text

    assert turn.rows_written == 0
    assert store.deferred and store.deferred[0][0] == "top_tracks"
    assert ("failure", "artist_top_tracks", "malformed") in health.events
    assert not [event for event in health.events if event[0] == "success"]
