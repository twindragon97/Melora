"""Saneo de los valores externos de ListenBrainz y MusicBrainz antes de que lleguen a una escritura."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import DataError, DBAPIError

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
    _parse_artist_tags,
    _parse_recording_metadata,
    _parse_similar_artists,
    _parse_top_recordings,
)
from melora.worker.listenbrainz_reader import ListenBrainzArtistReader

MBID = "11111111-1111-1111-1111-111111111111"


def _body(value: object) -> bytes:
    return json.dumps(value).encode()


def test_similares_quita_nul_y_control_y_acota_la_longitud() -> None:
    long_name = "x" * (MAX_EXTERNAL_TEXT_LENGTH + 100)
    parsed = _parse_similar_artists(
        _body(
            [
                {"artist_mbid": "a", "name": "Pink\u0000 Fl\noyd\u0007", "score": 2},
                {"artist_mbid": "b", "name": long_name, "score": 1},
            ]
        )
    )
    assert parsed is not None
    assert parsed[0].name == "Pink Floyd"
    assert len(parsed[1].name) == MAX_EXTERNAL_TEXT_LENGTH


def test_similares_con_un_nombre_que_queda_vacio_es_forma_inesperada() -> None:
    assert _parse_similar_artists(_body([{"artist_mbid": "a", "name": "\u0000\u0001", "score": 1}])) is None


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

    with pytest.raises(DBAPIError):
        await reader.run_turn(_access(), token="token-de-prueba")

    assert store.deferred == []


@pytest.mark.parametrize(
    "error",
    [DataError("INSERT", {}, Exception("NUL")), DBAPIError("INSERT", {}, _Orig("22021"))],
    ids=["data_error", "sqlstate_clase_22"],
)
async def test_un_data_error_de_la_escritura_se_trata_como_malformed_y_el_turno_no_aborta(
    error: DBAPIError,
) -> None:
    access = _access()
    store, health = _Store(error), _Health()
    reader = ListenBrainzArtistReader(
        provider=_Provider(), store=store, health=health, clock=lambda: datetime(2026, 1, 1, tzinfo=UTC)
    )

    turn = await reader.run_turn(access, token="token-de-prueba")

    assert turn.rows_written == 0
    assert store.deferred and store.deferred[0][0] == "top_tracks"
    assert ("failure", "artist_top_tracks", "malformed") in health.events
    assert not [event for event in health.events if event[0] == "success"]
