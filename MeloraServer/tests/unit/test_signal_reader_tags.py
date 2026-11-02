"""M23b S3b-2: las etiquetas del relleno dentro del turno de señales, con dobles (sin base ni red)."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from melora.lastfm.artist_graph import SIMILAR, STATUS_EMPTY, STATUS_OK, STATUS_UNKNOWN, TAGS, TOP_TRACKS, GraphSeed
from melora.personalization.duration_demand import DurationRequest
from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind
from melora.worker.signal_reader import SignalReader
from tests.unit.test_signal_reader import NOW, FakeGate, FakePacer, FakeSignals, FakeTurns
from tests.unit.test_signal_reader_durations import FakeDurationStore
from tests.unit.test_signal_reader_graph import FakeGraph, GraphClient

FRESH = NOW + timedelta(days=3)
POOL = (("p1", "p1"),)
TAGS_WANTED = (("rock", "Rock"), ("indie", "Indie"))
SEED = GraphSeed("a", "a")
INFO_BODY = {"track": {"name": "Uno", "duration": "215000"}}
TAG_BODY = {
    "tracks": {
        "track": [{"name": "Uno", "duration": "200", "artist": {"name": "Ana"}, "@attr": {"rank": "1"}}],
        "@attr": {"tag": "rock"},
    }
}
EMPTY_TAG_BODY = {"tracks": {"track": [], "@attr": {"tag": "rock"}}}


class TagClient(GraphClient):
    def __init__(self, pacer, tag_outcome=TAG_BODY) -> None:  # noqa: ANN001
        super().__init__(pacer)
        self.tag_outcome = tag_outcome

    def read(self, method, params):  # noqa: ANN001, ANN201
        if method == "track.getInfo":
            self.calls.append((method, params))
            return INFO_BODY
        if method == "tag.getTopTracks":
            self.calls.append((method, params))
            if isinstance(self.tag_outcome, Exception):
                raise self.tag_outcome
            return self.tag_outcome
        return super().read(method, params)


class FakeTagStore:
    def __init__(self) -> None:
        self.records: list[tuple[str, str, str, int]] = []

    async def record(self, tag_key, tag_name, status, rows, *, next_due_at) -> None:  # noqa: ANN001
        self.records.append((tag_key, tag_name, status, len(rows)))


def _reader(wanted=TAGS_WANTED, *, pool=(), durations=(), tag_outcome=TAG_BODY, calls_per_turn=8):  # noqa: ANN001, ANN202
    turns = FakeTurns([])
    pacer = FakePacer()
    client = TagClient(pacer, tag_outcome)
    graph = FakeGraph([SEED])
    graph.cache["a"] = {SIMILAR: FRESH, TAGS: FRESH, TOP_TRACKS: FRESH}
    graph.cache["p1"] = {}
    store = FakeTagStore()
    asked: list[object] = []

    async def pool_demand(user_id):  # noqa: ANN001, ANN202
        return list(pool)

    async def duration_demand(user_id):  # noqa: ANN001, ANN202
        return list(durations)

    async def tag_demand(user_id):  # noqa: ANN001, ANN202
        asked.append(user_id)
        return list(wanted)

    reader = SignalReader(
        turns, FakeSignals(turns), FakeGate(), pacer, client,  # type: ignore[arg-type]
        calls_per_turn=calls_per_turn, idle_seconds=5, clock=lambda: NOW, jitter=lambda: 0.0, graph=graph,
        pool_demand=pool_demand, duration_demand=duration_demand, duration_store=FakeDurationStore(),
        tag_demand=tag_demand, tag_store=store,
    )
    return reader, client, store, asked


def _run(reader) -> bool:  # noqa: ANN001
    return asyncio.run(reader.run_turn())


def _tag_calls(client) -> list[str]:  # noqa: ANN001
    return [params["tag"] for method, params in client.calls if method == "tag.getTopTracks"]


def test_sin_demanda_de_etiquetas_no_hay_ninguna_lectura_de_tag() -> None:
    reader, client, store, _ = _reader(())
    _run(reader)
    assert _tag_calls(client) == []
    assert store.records == []


def test_con_demanda_se_piden_solo_las_etiquetas_que_devuelve_la_demanda() -> None:
    reader, client, store, asked = _reader()
    assert _run(reader) is True
    assert _tag_calls(client) == ["Rock", "Indie"]
    assert [params["limit"] for method, params in client.calls if method == "tag.getTopTracks"] == ["50", "50"]
    assert [record[:3] for record in store.records] == [("rock", "Rock", STATUS_OK), ("indie", "Indie", STATUS_OK)]
    assert len(asked) == 1  # una vez por turno, no por llamada


def test_el_orden_es_pool_etiquetas_duraciones() -> None:
    reader, client, _, _ = _reader(
        TAGS_WANTED[:1], pool=POOL, durations=[DurationRequest(("p1", "uno"), "p1", "Uno")]
    )
    _run(reader)
    assert [method for method, _ in client.calls] == ["artist.getTopTracks", "tag.getTopTracks", "track.getInfo"]


def test_el_error_6_guarda_unknown() -> None:
    error = LastFmReadError(LastFmReadErrorKind.UNKNOWN_ENTITY, "tag.getTopTracks", 6)
    reader, _, store, _ = _reader(TAGS_WANTED[:1], tag_outcome=error)
    _run(reader)
    assert store.records == [("rock", "Rock", STATUS_UNKNOWN, 0)]


def test_una_respuesta_vacia_guarda_empty() -> None:
    reader, _, store, _ = _reader(TAGS_WANTED[:1], tag_outcome=EMPTY_TAG_BODY)
    _run(reader)
    assert store.records == [("rock", "Rock", STATUS_EMPTY, 0)]


def test_un_error_transitorio_no_guarda_y_se_aplaza_en_memoria() -> None:
    error = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "tag.getTopTracks")
    reader, client, store, _ = _reader(TAGS_WANTED[:1], tag_outcome=error)
    _run(reader)
    assert store.records == []
    assert "rock" in reader._tag_deferred  # noqa: SLF001
    _run(reader)
    assert _tag_calls(client) == ["Rock"]  # el aplazamiento impide repetirla en el turno siguiente


def test_una_respuesta_mal_formada_no_guarda() -> None:
    reader, _, store, _ = _reader(TAGS_WANTED[:1], tag_outcome={"tracks": "roto"})
    _run(reader)
    assert store.records == []
    assert "rock" in reader._tag_deferred  # noqa: SLF001


def test_las_etiquetas_respetan_calls_per_turn() -> None:
    reader, client, _, _ = _reader(calls_per_turn=1)
    _run(reader)
    assert len(_tag_calls(client)) == 1


def test_con_etiquetas_pendientes_no_hay_reposo_y_sin_nada_si() -> None:
    reader, *_ = _reader()
    _run(reader)
    assert reader._duration_idle == {}  # noqa: SLF001
    reader, *_ = _reader(())
    _run(reader)
    assert len(reader._duration_idle) == 1  # noqa: SLF001
