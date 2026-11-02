"""M23b S3d: los `top_tracks` del pool de Discovery dentro del turno de señales, con dobles (sin base ni red)."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from melora.lastfm.artist_graph import SIMILAR, TAGS, TOP_TRACKS, GraphSeed
from melora.personalization.duration_demand import DurationRequest
from melora.worker.signal_reader import SignalReader
from tests.unit.test_signal_reader import NOW, FakeGate, FakePacer, FakeSignals, FakeTurns
from tests.unit.test_signal_reader_durations import FakeDurationStore
from tests.unit.test_signal_reader_graph import FakeGraph, GraphClient

FRESH = NOW + timedelta(days=3)
POOL = (("p1", "p1"), ("p2", "p2"))
SEED = GraphSeed("a", "a")
INFO_BODY = {"track": {"name": "Uno", "duration": "215000"}}


class PoolClient(GraphClient):
    def read(self, method, params):  # noqa: ANN001, ANN201
        if method == "track.getInfo":
            self.calls.append((method, params))
            return INFO_BODY
        return super().read(method, params)


def _graph_with_fresh_seed() -> FakeGraph:
    graph = FakeGraph([SEED])
    graph.cache["a"] = {SIMILAR: FRESH, TAGS: FRESH, TOP_TRACKS: FRESH}
    return graph


def _reader(pool=POOL, *, graph=None, durations=(), calls_per_turn=6):  # noqa: ANN001, ANN202
    turns = FakeTurns([])
    pacer = FakePacer()
    client = PoolClient(pacer)
    graph = graph or _graph_with_fresh_seed()
    asked: list[object] = []

    async def pool_demand(user_id):  # noqa: ANN001, ANN202
        asked.append(user_id)
        return list(pool)

    async def duration_demand(user_id):  # noqa: ANN001, ANN202
        return list(durations)

    reader = SignalReader(
        turns, FakeSignals(turns), FakeGate(), pacer, client,  # type: ignore[arg-type]
        calls_per_turn=calls_per_turn, idle_seconds=5, clock=lambda: NOW, jitter=lambda: 0.0, graph=graph,
        pool_demand=pool_demand, duration_demand=duration_demand, duration_store=FakeDurationStore(),
    )
    return reader, graph, client, asked


def _run(reader) -> bool:  # noqa: ANN001
    return asyncio.run(reader.run_turn())


def test_se_piden_los_top_tracks_del_pool_sin_cache() -> None:
    reader, graph, client, asked = _reader()
    assert _run(reader) is True
    assert [(m, p["artist"]) for m, p in client.calls] == [("artist.getTopTracks", "p1"), ("artist.getTopTracks", "p2")]
    assert [(key, kind) for key, kind, *_ in graph.records] == [("p1", TOP_TRACKS), ("p2", TOP_TRACKS)]
    assert len(asked) == 1  # una vez por turno, no por llamada


def test_un_artista_del_pool_con_cache_vigente_no_se_pide() -> None:
    graph = _graph_with_fresh_seed()
    graph.cache["p1"] = {TOP_TRACKS: FRESH}
    reader, _, client, _ = _reader(graph=graph)
    _run(reader)
    assert [p["artist"] for _, p in client.calls] == ["p2"]


def test_un_top_tracks_vencido_se_vuelve_a_pedir() -> None:
    graph = _graph_with_fresh_seed()
    graph.cache["p1"] = {TOP_TRACKS: NOW - timedelta(seconds=1)}
    reader, _, client, _ = _reader(POOL[:1], graph=graph)
    _run(reader)
    assert [p["artist"] for _, p in client.calls] == ["p1"]


def test_sin_demanda_el_pool_viene_vacio_y_no_se_pide_nada() -> None:
    reader, _, client, _ = _reader(())
    assert _run(reader) is False
    assert client.calls == []


def test_el_orden_es_semillas_pool_duraciones() -> None:
    graph = FakeGraph([SEED])
    graph.cache["a"] = {SIMILAR: FRESH, TAGS: FRESH}  # a la semilla le falta `top_tracks`
    reader, _, client, _ = _reader(POOL[:1], graph=graph, durations=[DurationRequest(("p1", "uno"), "p1", "Uno")])
    _run(reader)
    assert [(m, p["artist"]) for m, p in client.calls] == [
        ("artist.getTopTracks", "a"),
        ("artist.getTopTracks", "p1"),
        ("track.getInfo", "p1"),
    ]


def test_el_pool_respeta_calls_per_turn() -> None:
    reader, _, client, _ = _reader(calls_per_turn=1)
    _run(reader)
    assert len(client.calls) == 1


def test_tras_pedir_el_pool_no_hay_reposo_aunque_aun_no_haya_duraciones() -> None:
    reader, *_ = _reader()
    _run(reader)
    assert reader._duration_idle == {}  # noqa: SLF001


def test_sin_pool_ni_duraciones_el_usuario_queda_en_reposo() -> None:
    reader, _, _, _ = _reader(())
    _run(reader)
    assert len(reader._duration_idle) == 1  # noqa: SLF001
