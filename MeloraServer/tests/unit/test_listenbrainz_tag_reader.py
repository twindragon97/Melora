from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from melora.listenbrainz.graph_writer import ClaimedTag
from melora.personalization.graph_provider_access import (
    TAG_TRACKS,
    TRACK_DURATION,
    GraphProviderInputs,
    graph_provider_access,
)
from melora.providers.listenbrainz import (
    ListenBrainzStatus,
    RecordingLengthResult,
    RecordingMetadata,
    RecordingMetadataResult,
    TagRecording,
    TagRecordingsResult,
)
from melora.worker.listenbrainz_reader import (
    CONSERVED_RETRY,
    LISTENBRAINZ_EMPTY_REFRESH,
    LISTENBRAINZ_REFRESH,
    MAX_LENGTH_LOOKUPS_PER_TURN,
    TAG_RECORDINGS_COUNT,
    ListenBrainzTagReader,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _mbid(number: int) -> str:
    return f"{number:08d}-0000-0000-0000-000000000000"


class _Provider:
    def __init__(self, recordings: int = 3) -> None:
        self.listed = TagRecordingsResult(
            ListenBrainzStatus.OK, tuple(TagRecording(_mbid(index), None) for index in range(1, recordings + 1))
        )
        self.described = RecordingMetadataResult(
            ListenBrainzStatus.OK,
            tuple(
                RecordingMetadata(_mbid(index), f"Song {index}", f"Artist {index}", None)
                for index in range(1, recordings + 1)
            ),
        )
        self.length = RecordingLengthResult(ListenBrainzStatus.OK, length_ms=180_000)
        self.calls: list[tuple[str, object]] = []
        self.raise_value_error = False

    async def tag_recordings(self, tag: str, *, count: int) -> TagRecordingsResult:
        self.calls.append(("tag_recordings", (tag, count)))
        if self.raise_value_error:
            raise ValueError("tag no puede estar vacia")
        return self.listed

    async def recording_metadata(self, recording_mbids: list[str]) -> RecordingMetadataResult:
        self.calls.append(("recording_metadata", list(recording_mbids)))
        return self.described

    async def recording_length(self, recording_mbid: str) -> RecordingLengthResult:
        self.calls.append(("recording_length", recording_mbid))
        return self.length

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


class _Store:
    def __init__(self, pending: int = 1) -> None:
        self.pending = pending
        self.tag_name = "Rock"
        self.records: list[tuple[str, str, list[RecordingMetadata], list[dict], dict[str, datetime]]] = []
        self.deferred: list[tuple[str, timedelta]] = []

    async def claim_tag(self, *, lease: timedelta) -> ClaimedTag | None:
        if self.pending <= 0:
            return None
        self.pending -= 1
        return ClaimedTag("rock", self.tag_name)

    async def defer_tag(self, tag_key: str, *, lease: timedelta) -> None:
        self.deferred.append((tag_key, lease))

    async def record_tag_tracks(self, tag_key, status, recordings, extra_durations, **due) -> bool:
        self.records.append((tag_key, status, list(recordings), list(extra_durations), due))
        return True


class _Health:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, str | None]] = []

    async def record_success(self, capability: str) -> None:
        self.events.append(("success", capability, None))

    async def record_failure(self, capability: str, reason: str) -> None:
        self.events.append(("failure", capability, reason))


def _access(*, failing: frozenset[str] = frozenset(), enabled: bool = True):
    return graph_provider_access(
        GraphProviderInputs(
            lastfm_key_configured=False,
            lastfm_pro_required=False,
            lastfm_stopped=False,
            listenbrainz_token_configured=False,
            listenbrainz_failing_capabilities=failing,
            listenbrainz_reader_enabled=enabled,
        )
    )


def _reader(provider, store, health) -> ListenBrainzTagReader:
    return ListenBrainzTagReader(provider=provider, store=store, health=health, clock=lambda: NOW, jitter=lambda: 0.0)


async def test_una_etiqueta_pide_grabaciones_luego_metadatos_y_escribe_ok() -> None:
    provider, store, health = _Provider(), _Store(), _Health()

    turn = await _reader(provider, store, health).run_turn(_access())

    assert provider.calls[0] == ("tag_recordings", ("Rock", TAG_RECORDINGS_COUNT))
    assert provider.calls[1] == ("recording_metadata", [_mbid(1), _mbid(2), _mbid(3)])
    tag_key, status, recordings, _, due = store.records[0]
    assert (tag_key, status, [item.recording_mbid for item in recordings]) == ("rock", "ok", [_mbid(1), _mbid(2), _mbid(3)])
    assert due["next_due_at"] == NOW + LISTENBRAINZ_REFRESH
    assert due["retry_due_at"] == NOW + CONSERVED_RETRY
    assert turn.rows_written == 1
    assert ("success", TAG_TRACKS, None) in health.events


async def test_sin_tag_tracks_en_fetchable_no_se_pide_nada() -> None:
    provider, store, health = _Provider(), _Store(), _Health()

    for access in (_access(failing=frozenset({TAG_TRACKS})), _access(enabled=False)):
        turn = await _reader(provider, store, health).run_turn(access)
        assert turn.rows_written == 0

    assert provider.calls == []
    assert store.pending == 1


async def test_sin_track_duration_no_se_buscan_duraciones_en_musicbrainz() -> None:
    provider, store, health = _Provider(), _Store(), _Health()

    await _reader(provider, store, health).run_turn(_access(failing=frozenset({TRACK_DURATION})))

    assert "recording_length" not in provider.names()
    assert store.records[0][3] == []


async def test_las_busquedas_de_duracion_tienen_tope_por_turno() -> None:
    provider, store, health = _Provider(recordings=MAX_LENGTH_LOOKUPS_PER_TURN + 4), _Store(), _Health()

    await _reader(provider, store, health).run_turn(_access())

    assert provider.names().count("recording_length") == MAX_LENGTH_LOOKUPS_PER_TURN
    extra = store.records[0][3]
    assert len(extra) == MAX_LENGTH_LOOKUPS_PER_TURN
    assert {row["source"] for row in extra} == {"musicbrainz_recording"}
    assert {row["duration_s"] for row in extra} == {180}


async def test_el_tope_de_duraciones_es_del_turno_y_no_de_cada_etiqueta() -> None:
    provider, store, health = _Provider(recordings=MAX_LENGTH_LOOKUPS_PER_TURN), _Store(pending=2), _Health()

    await _reader(provider, store, health).run_turn(_access())

    assert provider.names().count("recording_length") == MAX_LENGTH_LOOKUPS_PER_TURN
    assert len(store.records) == 2


async def test_la_que_ya_trae_duracion_no_se_busca() -> None:
    provider, store, health = _Provider(recordings=2), _Store(), _Health()
    provider.described = RecordingMetadataResult(
        ListenBrainzStatus.OK,
        (
            RecordingMetadata(_mbid(1), "Song 1", "Artist 1", 200_000),
            RecordingMetadata(_mbid(2), "Song 2", "Artist 2", None),
        ),
    )

    await _reader(provider, store, health).run_turn(_access())

    assert [call for call in provider.calls if call[0] == "recording_length"] == [("recording_length", _mbid(2))]


async def test_sin_titulo_no_se_guarda_y_si_nada_queda_la_etiqueta_es_empty() -> None:
    provider, store, health = _Provider(recordings=2), _Store(), _Health()
    provider.described = RecordingMetadataResult(ListenBrainzStatus.NOT_FOUND)

    turn = await _reader(provider, store, health).run_turn(_access())

    assert store.records[0][1:4] == ("empty", [], [])
    assert store.records[0][4]["next_due_at"] == NOW + LISTENBRAINZ_EMPTY_REFRESH
    assert turn.rows_written == 1
    assert "recording_length" not in provider.names()


async def test_las_grabaciones_sin_artista_se_descartan_y_las_demas_se_conservan() -> None:
    provider, store, health = _Provider(recordings=2), _Store(), _Health()
    provider.described = RecordingMetadataResult(
        ListenBrainzStatus.OK,
        (RecordingMetadata(_mbid(1), "Song 1", None, 1000), RecordingMetadata(_mbid(2), "Song 2", "Artist 2", None)),
    )

    await _reader(provider, store, health).run_turn(_access())

    assert provider.names().count("recording_length") == 1
    assert provider.calls[-1] == ("recording_length", _mbid(2))


async def test_lote_de_etiqueta_vacio_deja_la_fila_empty_y_anota_exito() -> None:
    provider, store, health = _Provider(), _Store(), _Health()
    provider.listed = TagRecordingsResult(ListenBrainzStatus.NOT_FOUND)

    await _reader(provider, store, health).run_turn(_access())

    assert store.records[0][1] == "empty"
    assert provider.names() == ["tag_recordings"]
    assert health.events == [("success", TAG_TRACKS, None)]


async def test_un_nombre_invalido_deja_la_fila_empty_sin_abortar() -> None:
    provider, store, health = _Provider(), _Store(pending=2), _Health()
    store.tag_name = "  "

    turn = await _reader(provider, store, health).run_turn(_access())

    assert [record[1] for record in store.records] == ["empty", "empty"]
    assert turn.rows_written == 2
    assert provider.calls == []


async def test_un_value_error_del_adaptador_se_propaga_y_no_aplaza_la_etiqueta_en_silencio() -> None:
    provider, store, health = _Provider(), _Store(pending=2), _Health()
    provider.raise_value_error = True

    with pytest.raises(ValueError, match="tag no puede estar vacia"):
        await _reader(provider, store, health).run_turn(_access())

    assert store.records == []
    assert store.deferred == []
    assert not any(event[0] == "failure" for event in health.events)


async def test_un_malformado_de_los_metadatos_aparta_la_etiqueta_y_sigue_con_la_siguiente() -> None:
    provider, store, health = _Provider(), _Store(pending=3), _Health()
    provider.described = RecordingMetadataResult(ListenBrainzStatus.TOO_LARGE)

    await _reader(provider, store, health).run_turn(_access())

    assert store.records == []
    assert store.deferred == [("rock", CONSERVED_RETRY)] * 3
    assert store.pending == 0


class _FailingWriteStore(_Store):
    async def record_tag_tracks(self, tag_key, status, recordings, extra_durations, **due) -> bool:
        raise RuntimeError("la escritura falla")


async def test_si_la_escritura_falla_no_se_anota_exito_ni_de_la_etiqueta_ni_de_la_duracion() -> None:
    provider, store, health = _Provider(recordings=2), _FailingWriteStore(), _Health()

    with pytest.raises(RuntimeError, match="la escritura falla"):
        await _reader(provider, store, health).run_turn(_access())

    assert "recording_length" in provider.names()
    assert not any(event == "success" for event, _, _ in health.events)


async def test_si_la_escritura_de_una_etiqueta_vacia_falla_no_se_anota_exito() -> None:
    provider, store, health = _Provider(), _FailingWriteStore(), _Health()
    provider.listed = TagRecordingsResult(ListenBrainzStatus.NOT_FOUND)

    with pytest.raises(RuntimeError, match="la escritura falla"):
        await _reader(provider, store, health).run_turn(_access())

    assert health.events == []


async def test_un_limite_en_las_grabaciones_corta_el_turno_sin_escribir() -> None:
    provider, store, health = _Provider(), _Store(pending=3), _Health()
    provider.listed = TagRecordingsResult(ListenBrainzStatus.RATE_LIMITED, retry_after_seconds=30.0)

    turn = await _reader(provider, store, health).run_turn(_access())

    assert store.records == []
    assert turn.rate_limited_capability == TAG_TRACKS
    assert health.events == [("failure", TAG_TRACKS, "rate_limited")]
    assert store.pending == 2


async def test_un_limite_en_los_metadatos_corta_el_turno_aunque_traiga_lo_parcial() -> None:
    provider, store, health = _Provider(), _Store(pending=2), _Health()
    provider.described = RecordingMetadataResult(
        ListenBrainzStatus.RATE_LIMITED, (RecordingMetadata(_mbid(1), "Song 1", "Artist 1", None),)
    )

    turn = await _reader(provider, store, health).run_turn(_access())

    assert store.records == []
    assert turn.rate_limited_capability == TAG_TRACKS


async def test_un_fallo_sostenido_anota_la_salud_y_no_sigue_con_mas_etiquetas() -> None:
    provider, store, health = _Provider(), _Store(pending=3), _Health()
    provider.listed = TagRecordingsResult(ListenBrainzStatus.UNAVAILABLE)

    turn = await _reader(provider, store, health).run_turn(_access())

    assert store.records == []
    assert turn.rate_limited_capability is None
    assert health.events == [("failure", TAG_TRACKS, "unavailable")]
    assert provider.names() == ["tag_recordings"]


async def test_un_limite_de_musicbrainz_escribe_la_etiqueta_y_corta_el_turno() -> None:
    provider, store, health = _Provider(recordings=2), _Store(pending=3), _Health()
    provider.length = RecordingLengthResult(ListenBrainzStatus.RATE_LIMITED)

    turn = await _reader(provider, store, health).run_turn(_access())

    assert len(store.records) == 1
    assert store.records[0][1] == "ok"
    assert store.records[0][3] == []
    assert turn.rate_limited_capability == TRACK_DURATION
    assert provider.names().count("recording_length") == 1
    assert ("failure", TRACK_DURATION, "rate_limited") in health.events


async def test_una_duracion_que_musicbrainz_no_tiene_anota_exito_y_no_escribe_fila() -> None:
    provider, store, health = _Provider(recordings=1), _Store(), _Health()
    provider.length = RecordingLengthResult(ListenBrainzStatus.OK, length_ms=None)

    await _reader(provider, store, health).run_turn(_access())

    assert store.records[0][3] == []
    assert ("success", TRACK_DURATION, None) in health.events
