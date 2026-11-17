"""S28 (§7.12): una coincidencia confirmada apunta el canal al artista. Conexión simulada."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from melora.catalog.artist_identity import (
    RefOutcome,
    record_ref_for_artist,
    record_youtube_music_ref_if_absent,
)
from melora.matching.models import Band
from melora.matching.service import channel_to_record
from melora.providers.catalog import ArtistRef, CandidateTrack

_CHANNEL = "UC" + "a" * 22
_ARTIST = uuid.uuid4()
_TRACK = uuid.uuid4()


def _chosen(
    *,
    band: Band = Band.HIGH,
    video_type: str | None = "MUSIC_VIDEO_TYPE_ATV",
    provider_id: str | None = _CHANNEL,
    artists: bool = True,
) -> Any:
    candidate = CandidateTrack(
        video_id="v" * 11,
        title="t",
        artists=(ArtistRef(name="Queen", provider_id=provider_id),) if artists else (),
        video_type=video_type,
    )
    return SimpleNamespace(candidate=candidate, band=band)


def _gate(chosen: Any, *, asserted: bool = True, confidence: str = "matched_auto") -> str | None:
    return channel_to_record(chosen, asserted=asserted, confidence=confidence)


def test_camino_feliz_devuelve_el_canal() -> None:
    assert _gate(_chosen()) == _CHANNEL


@pytest.mark.parametrize("confidence", ["asserted", "matched_manual", "matched_auto"])
def test_las_tres_confianzas_que_identifican_valen(confidence: str) -> None:
    assert _gate(_chosen(), confidence=confidence) == _CHANNEL


def test_no_escribe_si_la_afirmacion_no_quedo_en_pie() -> None:
    assert _gate(_chosen(), asserted=False) is None


def test_no_escribe_con_un_videoclip() -> None:
    assert _gate(_chosen(video_type="MUSIC_VIDEO_TYPE_OMV")) is None


def test_no_escribe_sin_tipo_de_video() -> None:
    assert _gate(_chosen(video_type=None)) is None


def test_no_escribe_sin_id_de_artista() -> None:
    assert _gate(_chosen(provider_id=None)) is None


def test_no_escribe_sin_artistas() -> None:
    assert _gate(_chosen(artists=False)) is None


def test_no_escribe_con_un_id_mal_formado() -> None:
    assert _gate(_chosen(provider_id="MPREb_" + "a" * 11)) is None


def test_no_escribe_en_banda_inferior() -> None:
    assert _gate(_chosen(band=Band.MEDIUM)) is None


def test_no_escribe_con_una_confianza_desconocida() -> None:
    assert _gate(_chosen(), confidence="provider_declared") is None


class _Rows:
    def __init__(self, row: Any) -> None:
        self._row = row

    def one_or_none(self) -> Any:
        return self._row


class _FakeConnection:
    """`scalars` sirve las lecturas sueltas; `primary` es la fila (artista, nombre) de la pista."""

    def __init__(self, scalars: list[Any], primary: Any = "default") -> None:
        self._scalars = list(scalars)
        self._primary = (
            SimpleNamespace(artist_id=_ARTIST, name_normalized="queen")
            if primary == "default"
            else primary
        )
        self.executed: list[tuple[str, dict[str, Any]]] = []

    async def scalar(self, statement: Any, params: dict[str, Any]) -> Any:
        self.executed.append((str(statement), params))
        return self._scalars.pop(0)

    async def execute(self, statement: Any, params: dict[str, Any]) -> _Rows | None:
        self.executed.append((str(statement), params))
        if str(statement).lstrip().startswith("SELECT track.primary_artist_id"):
            return _Rows(self._primary)
        return None

    def writes(self) -> list[str]:
        return [s for s, _ in self.executed if s.lstrip().startswith("INSERT")]


_LIVE = uuid.uuid4()


@pytest.fixture(autouse=True)
def locked(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Sustituye el bloqueo (necesita base de datos): anota lo pedido y devuelve `live_of[id]` o el mismo id."""
    state: dict[str, Any] = {"asked": [], "live_of": {}}

    async def fake_lock(connection: Any, artist_id: uuid.UUID) -> uuid.UUID:
        state["asked"].append(artist_id)
        return state["live_of"].get(artist_id, artist_id)

    monkeypatch.setattr("melora.catalog.artist_identity.lock_live_artist_id", fake_lock)
    return state


async def test_bloquea_el_artista_y_escribe_la_referencia_en_el_vivo(
    locked: dict[str, Any],
) -> None:
    locked["live_of"][_ARTIST] = _LIVE
    connection = _FakeConnection([None, None, _LIVE])

    assert await _record(connection) is True

    assert locked["asked"] == [_ARTIST]
    assert connection.executed[3][1]["artist_id"] == _LIVE


async def test_record_ref_for_artist_bloquea_al_artista_que_le_llega_de_fuera(
    locked: dict[str, Any],
) -> None:
    locked["live_of"][_ARTIST] = _LIVE
    connection = _FakeConnection([1])

    outcome = await record_ref_for_artist(
        connection,  # type: ignore[arg-type]
        artist_id=_ARTIST,
        channel_id=_CHANNEL,
    )

    assert outcome is RefOutcome.ARTIST_ALREADY_HAS_REF
    assert locked["asked"] == [_ARTIST]
    assert connection.executed[0][1]["artist_id"] == _LIVE


async def test_sin_pista_no_se_bloquea_nada(locked: dict[str, Any]) -> None:
    assert await _record(_FakeConnection([], primary=None)) is False
    assert locked["asked"] == []


async def _record(connection: _FakeConnection, credited_name: str = "Queen") -> bool:
    return await record_youtube_music_ref_if_absent(
        connection,  # type: ignore[arg-type]
        track_id=_TRACK,
        channel_id=_CHANNEL,
        credited_name=credited_name,
    )


async def test_inserta_la_referencia_y_encola_la_consulta() -> None:
    # artista de la pista, sin referencia, canal libre, inserción efectiva.
    connection = _FakeConnection([None, None, _ARTIST])

    assert await _record(connection) is True

    inserts = connection.writes()
    assert "INSERT INTO artist_provider_ref" in inserts[0]
    assert "ON CONFLICT (provider, external_id) DO NOTHING" in inserts[0]
    assert "INSERT INTO musicbrainz_lookup" in inserts[1]
    assert connection.executed[3][1] == {
        "artist_id": _ARTIST,
        "provider": "youtube_music",
        "external_id": _CHANNEL,
        "confidence": "provider_declared",
    }
    assert connection.executed[4][1] == {"channel_id": _CHANNEL, "status": "pending"}


async def test_no_escribe_si_el_artista_ya_tiene_referencia() -> None:
    connection = _FakeConnection([1])

    assert await _record(connection) is False
    assert connection.writes() == []


async def test_no_escribe_si_el_canal_es_de_otro_artista(
    caplog: pytest.LogCaptureFixture,
) -> None:
    connection = _FakeConnection([None, uuid.uuid4()])

    with caplog.at_level("INFO"):
        assert await _record(connection) is False

    assert connection.writes() == []
    assert _CHANNEL not in caplog.text
    assert str(_ARTIST) not in caplog.text


async def test_no_escribe_si_la_pista_no_existe() -> None:
    connection = _FakeConnection([], primary=None)

    assert await _record(connection) is False
    assert connection.writes() == []


async def test_no_encola_si_otra_peticion_gano_la_insercion() -> None:
    connection = _FakeConnection([None, None, None])

    assert await _record(connection) is False
    assert len(connection.writes()) == 1


async def test_el_credito_con_el_mismo_nombre_normalizado_escribe() -> None:
    connection = _FakeConnection([None, None, _ARTIST])

    assert await _record(connection, "  QUEEN ") is True


async def test_artista_con_nombre_unido_no_recibe_el_canal_de_uno_de_los_dos(
    caplog: pytest.LogCaptureFixture,
) -> None:
    connection = _FakeConnection(
        [], primary=SimpleNamespace(artist_id=_ARTIST, name_normalized="lady gaga & bradley cooper")
    )

    with caplog.at_level("INFO"):
        assert await _record(connection, "Lady Gaga") is False

    assert connection.writes() == []
    assert len(connection.executed) == 1  # sólo la lectura de la pista
    assert _CHANNEL not in caplog.text
    assert str(_ARTIST) not in caplog.text
