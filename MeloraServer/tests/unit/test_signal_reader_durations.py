"""M23b S3c-2: las duraciones de los mixes dentro del turno de señales, con dobles (sin base ni red)."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from melora.lastfm.pacer import Priority
from melora.personalization.duration_demand import DurationRequest
from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind
from melora.worker.signal_reader import DURATION_IDLE, SignalReader
from tests.unit.test_signal_reader import (
    NOW,
    USER,
    FakeClient,
    FakeGate,
    FakePacer,
    FakeSignals,
    FakeTurns,
    _due,
)

REQUESTS = (
    DurationRequest(("a", "uno"), "Artista A", "Uno"),
    DurationRequest(("b", "dos"), "Artista B", "Dos"),
    DurationRequest(("c", "tres"), "Artista C", "Tres"),
)
INFO_BODY = {"track": {"name": "Uno", "duration": "215000"}}


class FakeDurationStore:
    def __init__(self) -> None:
        self.records: list[tuple[tuple[str, str], int | None]] = []

    async def record_from_track_info(self, key, duration_s) -> None:  # noqa: ANN001
        self.records.append((key, duration_s))


class InfoClient(FakeClient):
    def __init__(self, pacer, outcome=None) -> None:  # noqa: ANN001
        super().__init__(pacer)
        self.info_outcome = INFO_BODY if outcome is None else outcome

    def read(self, method, params):  # noqa: ANN001, ANN201
        self.had_permit.append(self._pacer.inside)
        self.calls.append((method, params))
        if isinstance(self.info_outcome, Exception):
            raise self.info_outcome
        return self.info_outcome


def _reader(requests=REQUESTS, *, outcome=None, calls_per_turn=5, due=()):  # noqa: ANN001, ANN202
    turns = FakeTurns(list(due))
    pacer = FakePacer()
    client = InfoClient(pacer, outcome)
    store = FakeDurationStore()
    asked: list[object] = []

    async def demand(user_id):  # noqa: ANN001, ANN202
        asked.append(user_id)
        return list(requests)

    reader = SignalReader(
        turns, FakeSignals(turns), FakeGate(), pacer, client,  # type: ignore[arg-type]
        calls_per_turn=calls_per_turn, idle_seconds=5, clock=lambda: NOW, jitter=lambda: 0.0,
        duration_demand=demand, duration_store=store,
    )
    return reader, turns, client, store, pacer, asked


def _run(reader) -> bool:  # noqa: ANN001
    return asyncio.run(reader.run_turn())


def test_se_pide_track_get_info_sin_autocorrect_y_se_guardan_los_segundos() -> None:
    reader, _, client, store, pacer, _ = _reader(REQUESTS[:1])
    assert _run(reader) is True
    assert client.calls == [("track.getInfo", {"artist": "Artista A", "track": "Uno", "autocorrect": "0"})]
    assert store.records == [(("a", "uno"), 215)]
    assert pacer.priorities == [Priority.P4]
    assert client.had_permit == [True]
    assert pacer.successes == [1]


def test_el_error_6_guarda_null() -> None:
    error = LastFmReadError(LastFmReadErrorKind.UNKNOWN_ENTITY, "track.getInfo", 6)
    reader, _, _, store, _, _ = _reader(REQUESTS[:1], outcome=error)
    _run(reader)
    assert store.records == [(("a", "uno"), None)]


def test_sin_duracion_en_la_respuesta_guarda_null() -> None:
    reader, _, _, store, _, _ = _reader(REQUESTS[:1], outcome={"track": {"name": "Uno"}})
    _run(reader)
    assert store.records == [(("a", "uno"), None)]


def test_una_respuesta_malformada_no_deja_fila_y_se_aplaza() -> None:
    reader, _, client, store, _, _ = _reader(REQUESTS[:1], outcome={"nada": {}})
    assert _run(reader) is True
    assert store.records == []
    assert _run(reader) is False  # aplazada en memoria: no se repite la petición
    assert len(client.calls) == 1


def test_un_error_transitorio_no_deja_fila() -> None:
    boom = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "track.getInfo")
    reader, _, _, store, pacer, _ = _reader(REQUESTS[:1], outcome=boom)
    _run(reader)
    assert store.records == []
    assert pacer.successes == []


def test_sin_demanda_no_se_pide_nada_y_el_usuario_queda_en_reposo() -> None:
    reader, turns, client, store, _, asked = _reader(())
    assert _run(reader) is False
    assert client.calls == [] and store.records == []
    assert asked == [USER]
    _run(reader)
    assert turns.idle_users == frozenset({USER})  # el claim siguiente ya lo excluye


def test_el_reposo_acaba_pasado_el_plazo() -> None:
    now = [NOW]
    reader, turns, *_ = _reader(())
    reader._clock = lambda: now[0]  # noqa: SLF001
    _run(reader)
    now[0] = NOW + DURATION_IDLE + timedelta(seconds=1)
    _run(reader)
    assert turns.idle_users == frozenset()


def test_respeta_calls_per_turn_y_calcula_la_lista_una_vez() -> None:
    reader, _, client, store, _, asked = _reader(calls_per_turn=2)
    _run(reader)
    assert len(client.calls) == 2 and len(store.records) == 2
    assert asked == [USER]


def test_las_senales_van_antes_que_las_duraciones() -> None:
    reader, _, client, _, _, _ = _reader(due=[_due("recent")], calls_per_turn=2)
    _run(reader)
    assert [method for method, _ in client.calls] == ["user.getRecentTracks", "track.getInfo"]


def test_las_dos_dependencias_van_juntas() -> None:
    turns = FakeTurns([])
    pacer = FakePacer()
    try:
        SignalReader(
            turns, FakeSignals(turns), FakeGate(), pacer, InfoClient(pacer),  # type: ignore[arg-type]
            calls_per_turn=1, idle_seconds=5, duration_store=FakeDurationStore(),
        )
    except ValueError:
        return
    raise AssertionError("debía fallar")
