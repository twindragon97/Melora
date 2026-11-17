"""S24: relleno de referencias de YouTube Music. Motor y proveedor simulados."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from melora.catalog.artist_backfill import backfill_provider_ids
from melora.providers.catalog import ArtistRef, SongDetails
from melora.providers.errors import UpstreamUnavailable

_CHANNEL = "UC" + "a" * 22
_ATV = "MUSIC_VIDEO_TYPE_ATV"
_OMV = "MUSIC_VIDEO_TYPE_OMV"


@pytest.fixture(autouse=True)
def _identity_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutraliza el bloqueo de artista (S10b), que necesita una conexión real y aquí es falsa.

    Lo que esto cuesta, y conviene saberlo antes de copiarlo a otro fichero: estas pruebas dejan de
    detectar que el relleno escriba sobre un artista absorbido. La red de esa regresión está en
    `test_confirmed_match_artist_ref.py`, que sí comprueba que `record_ref_for_artist` bloquea y usa
    el id vivo. Si el doble de conexión de un fichero nuevo puede responder a la consulta del
    bloqueo, es mejor eso que repetir esta sustitución.
    """

    async def fake_lock(connection: Any, artist_id: uuid.UUID) -> uuid.UUID:
        return artist_id

    monkeypatch.setattr("melora.catalog.artist_identity.lock_live_artist_id", fake_lock)


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _Context:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    async def __aenter__(self) -> _FakeConnection:
        return self._connection

    async def __aexit__(self, *_rest: Any) -> None:
        return None


class _FakeConnection:
    """`scalar` responde en orden: sin-grabación, y luego las lecturas de cada artista."""

    def __init__(self, rows: list[Any], scalars: list[Any]) -> None:
        self._rows = rows
        self._scalars = list(scalars)
        self.writes: list[str] = []

    async def execute(self, statement: Any, params: Any = None) -> _Rows:
        sql = str(statement)
        if sql.lstrip().startswith("INSERT"):
            self.writes.append(sql)
        return _Rows(self._rows)

    async def scalar(self, statement: Any, params: Any = None) -> Any:
        sql = str(statement)
        if sql.lstrip().startswith("INSERT"):
            self.writes.append(sql)
        return self._scalars.pop(0)


class _FakeEngine:
    def __init__(self, rows: list[Any], scalars: list[Any]) -> None:
        self.connection = _FakeConnection(rows, scalars)

    def connect(self) -> _Context:
        return _Context(self.connection)

    def begin(self) -> _Context:
        return _Context(self.connection)


class _FakeProvider:
    def __init__(
        self,
        outcome: SongDetails | Exception,
        credit: ArtistRef | Exception | None = ArtistRef("Artist", _CHANNEL),
    ) -> None:
        self._outcome = outcome
        self._credit = credit
        self.calls: list[str] = []
        self.credit_calls: list[str] = []

    async def get_first_artist_credit(self, video_id: str) -> ArtistRef | None:
        self.credit_calls.append(video_id)
        if isinstance(self._credit, Exception):
            raise self._credit
        return self._credit

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.calls.append(video_id)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def _song(video_type: str | None = _ATV, channel_id: str | None = _CHANNEL) -> SongDetails:
    return SongDetails(video_id="v" * 11, video_type=video_type, channel_id=channel_id)


_ONE_ARTIST = [(uuid.uuid4(), "artist", ["v" * 11])]


async def _run(
    engine: _FakeEngine, provider: _FakeProvider, *, dry_run: bool = False
) -> Any:
    return await backfill_provider_ids(
        engine,  # type: ignore[arg-type]
        provider,  # type: ignore[arg-type]
        limit=None,
        dry_run=dry_run,
    )


async def test_atv_rellena_la_referencia_y_encola() -> None:
    # sin-grabación=0; artista sin ref, canal libre, inserción efectiva.
    engine = _FakeEngine(_ONE_ARTIST, [0, None, None, "inserted"])

    summary = await _run(engine, _FakeProvider(_song()))

    assert (summary.examined, summary.filled) == (1, 1)
    assert "artist_provider_ref" in engine.connection.writes[0]
    assert "musicbrainz_lookup" in engine.connection.writes[1]


async def test_un_videoclip_no_escribe_y_se_cuenta() -> None:
    engine = _FakeEngine(_ONE_ARTIST, [0])

    summary = await _run(engine, _FakeProvider(_song(video_type=_OMV)))

    assert summary.not_official_audio == 1
    assert summary.filled == 0
    assert engine.connection.writes == []


async def test_atv_sin_canal_valido_no_escribe_y_se_cuenta() -> None:
    engine = _FakeEngine(_ONE_ARTIST, [0])

    summary = await _run(engine, _FakeProvider(_song(channel_id=None)))

    assert summary.not_official_audio == 1
    assert engine.connection.writes == []


async def test_sin_grabaciones_no_llama_al_proveedor_y_se_informa() -> None:
    engine = _FakeEngine([], [3])
    provider = _FakeProvider(_song())

    summary = await _run(engine, provider)

    assert (summary.examined, summary.without_recording) == (0, 3)
    assert provider.calls == []


async def test_canal_de_otro_artista_es_un_conflicto_y_no_escribe() -> None:
    engine = _FakeEngine(_ONE_ARTIST, [0, None, uuid.uuid4()])

    summary = await _run(engine, _FakeProvider(_song()))

    assert (summary.conflicts, summary.filled) == (1, 0)
    assert engine.connection.writes == []


async def test_dry_run_consulta_pero_no_escribe_nada() -> None:
    engine = _FakeEngine(_ONE_ARTIST, [0, None])
    provider = _FakeProvider(_song())

    summary = await _run(engine, provider, dry_run=True)

    assert (summary.would_fill, summary.filled) == (1, 0)
    assert provider.calls == ["v" * 11]
    assert engine.connection.writes == []


async def test_dry_run_cuenta_el_conflicto_sin_escribir() -> None:
    engine = _FakeEngine(_ONE_ARTIST, [0, uuid.uuid4()])

    summary = await _run(engine, _FakeProvider(_song()), dry_run=True)

    assert (summary.conflicts, summary.would_fill) == (1, 0)
    assert engine.connection.writes == []


async def test_un_error_del_proveedor_se_cuenta_y_no_aborta() -> None:
    rows = [(uuid.uuid4(), "artist", ["a" * 11]), (uuid.uuid4(), "artist", ["b" * 11])]
    engine = _FakeEngine(rows, [0])

    summary = await _run(engine, _FakeProvider(UpstreamUnavailable("caído")))

    assert (summary.examined, summary.provider_errors) == (2, 2)
    assert engine.connection.writes == []


async def test_credito_con_otro_nombre_no_escribe_y_se_cuenta() -> None:
    # El artista se llama como el `author` junto («lady gaga bradley cooper»);
    # el canal es el de Lady Gaga: no se le asocia.
    rows = [(uuid.uuid4(), "lady gaga bradley cooper", ["v" * 11])]
    engine = _FakeEngine(rows, [0])
    provider = _FakeProvider(_song(), credit=ArtistRef("Lady Gaga", _CHANNEL))

    summary = await _run(engine, provider)

    assert (summary.name_mismatch, summary.filled) == (1, 0)
    assert engine.connection.writes == []


async def test_credito_de_otro_canal_o_ausente_no_escribe_y_se_cuenta() -> None:
    other_channel = ArtistRef("Artist", "UC" + "b" * 22)
    for credit in (other_channel, None):
        engine = _FakeEngine(_ONE_ARTIST, [0])
        summary = await _run(engine, _FakeProvider(_song(), credit=credit))
        assert (summary.name_mismatch, summary.filled) == (1, 0)
        assert engine.connection.writes == []


async def test_nombre_del_credito_se_compara_normalizado() -> None:
    engine = _FakeEngine(_ONE_ARTIST, [0, None, None, "inserted"])

    summary = await _run(engine, _FakeProvider(_song(), credit=ArtistRef("  ARTIST ", _CHANNEL)))

    assert (summary.filled, summary.name_mismatch) == (1, 0)


async def test_error_al_pedir_el_credito_se_cuenta_como_error_del_proveedor() -> None:
    engine = _FakeEngine(_ONE_ARTIST, [0])

    summary = await _run(
        engine, _FakeProvider(_song(), credit=UpstreamUnavailable("caído"))
    )

    assert (summary.provider_errors, summary.filled) == (1, 0)
    assert engine.connection.writes == []


async def test_artista_que_ya_tiene_referencia_se_cuenta_como_carrera_perdida() -> None:
    # Entre la lectura de candidatos y la escritura otro proceso le puso referencia.
    engine = _FakeEngine(_ONE_ARTIST, [0, 1])

    summary = await _run(engine, _FakeProvider(_song()))

    assert (summary.lost_race, summary.filled) == (1, 0)
    assert engine.connection.writes == []


class _ScriptedProvider(_FakeProvider):
    """Una respuesta por llamada a `get_song_details`, en orden."""

    def __init__(self, outcomes: list[SongDetails | Exception]) -> None:
        super().__init__(_song())
        self._script = list(outcomes)

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.calls.append(video_id)
        outcome = self._script.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


_THREE_RECORDINGS = [(uuid.uuid4(), "artist", ["a" * 11, "b" * 11, "c" * 11])]


async def test_primero_un_videoclip_y_despues_un_atv_rellena() -> None:
    engine = _FakeEngine(_THREE_RECORDINGS, [0, None, None, "inserted"])
    provider = _ScriptedProvider([_song(video_type=_OMV), _song()])

    summary = await _run(engine, provider)

    assert (summary.filled, summary.not_official_audio) == (1, 0)
    assert provider.calls == ["a" * 11, "b" * 11]
    assert provider.credit_calls == ["b" * 11]


async def test_tres_videoclips_se_cuentan_y_hacen_exactamente_tres_llamadas() -> None:
    engine = _FakeEngine(_THREE_RECORDINGS, [0])
    provider = _ScriptedProvider([_song(video_type=_OMV)] * 3)

    summary = await _run(engine, provider)

    assert (summary.not_official_audio, summary.filled) == (1, 0)
    assert len(provider.calls) == 3
    assert engine.connection.writes == []


async def test_un_error_en_una_grabacion_pasa_a_la_siguiente() -> None:
    engine = _FakeEngine(_THREE_RECORDINGS, [0, None, None, "inserted"])
    provider = _ScriptedProvider([UpstreamUnavailable("caído"), _song()])

    summary = await _run(engine, provider)

    assert (summary.provider_errors, summary.filled) == (1, 1)
    assert provider.calls == ["a" * 11, "b" * 11]


async def test_si_alguna_fallo_y_ninguna_es_atv_no_se_da_por_sin_audio_oficial() -> None:
    engine = _FakeEngine(_THREE_RECORDINGS, [0])
    provider = _ScriptedProvider(
        [UpstreamUnavailable("caído"), _song(video_type=_OMV), _song(video_type=_OMV)]
    )

    summary = await _run(engine, provider)

    assert (summary.provider_errors, summary.not_official_audio) == (1, 0)
