"""S8: el grafo por artista dentro del turno de señales, con dobles (sin base ni red)."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import pytest
from sqlalchemy.exc import DataError, OperationalError

from melora.lastfm.artist_graph import SIMILAR, STATUS_EMPTY, STATUS_OK, STATUS_UNKNOWN, TAGS, CachedArtist, GraphSeed
from melora.lastfm.pacer import Priority
from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind
from melora.worker.signal_reader import SignalReader
from tests.unit.test_signal_reader import (
    NOW,
    FakeClient,
    FakeGate,
    FakePacer,
    FakeSignals,
    FakeTurns,
    _due,
)

SIMILAR_BODY = {
    "similarartists": {
        "artist": [{"name": "Otro", "match": "0.9"}],
        "@attr": {"artist": "Led Zeppelin"},
    }
}
TAGS_BODY = {"toptags": {"tag": [{"name": "rock", "count": "100"}], "@attr": {"artist": "Led Zeppelin"}}}
EMPTY_SIMILAR_BODY = {"similarartists": {"artist": [], "@attr": {"artist": "Led Zeppelin"}}}
SEEDS = [GraphSeed("a", "Artista A"), GraphSeed("b", "Artista B")]


class FakeGraph:
    """Como el almacén real: lo guardado queda con su plazo y deja de estar pendiente."""

    def __init__(self, seeds=SEEDS) -> None:  # noqa: ANN001
        self.seeds_list = list(seeds)
        self.cache: dict[str, dict[str, object]] = {}
        self.records: list[tuple] = []
        self.apply = True

    async def seeds(self, user_id):  # noqa: ANN001, ANN201
        return list(self.seeds_list)

    async def cached(self, artist_keys):  # noqa: ANN001, ANN201
        return {
            key: CachedArtist(row.get(SIMILAR), row.get(TAGS)) for key, row in self.cache.items() if key in artist_keys
        }

    async def record(self, guard, work, status, rows, *, queried_name, next_due_at):  # noqa: ANN001, ANN201
        self.records.append((work.seed.artist_key, work.kind, status, len(rows), queried_name, next_due_at))
        if self.apply:
            self.cache.setdefault(work.seed.artist_key, {})[work.kind] = next_due_at
        return self.apply


class GraphClient(FakeClient):
    def __init__(self, pacer, similar=SIMILAR_BODY, tags=TAGS_BODY) -> None:  # noqa: ANN001
        super().__init__(pacer)
        self.similar, self.tags = similar, tags

    def read(self, method, params):  # noqa: ANN001, ANN201
        self.had_permit.append(self._pacer.inside)
        self.calls.append((method, params))
        body = self.similar if method == "artist.getSimilar" else self.tags
        if isinstance(body, Exception):
            raise body
        return body


def _graph_reader(due=(), *, graph=None, calls_per_turn=5, pacer=None, client_kwargs=None, jitter=0.0):  # noqa: ANN001, ANN202
    turns = FakeTurns(list(due))
    signals = FakeSignals(turns)
    pacer = pacer or FakePacer()
    client = GraphClient(pacer, **(client_kwargs or {}))
    gate = FakeGate()
    graph = graph or FakeGraph()
    reader = SignalReader(
        turns, signals, gate, pacer, client,  # type: ignore[arg-type]
        calls_per_turn=calls_per_turn, idle_seconds=5, clock=lambda: NOW, jitter=lambda: jitter, graph=graph,
    )
    return reader, graph, client, pacer, gate


def _run(reader) -> bool:  # noqa: ANN001
    return asyncio.run(reader.run_turn())


def test_sin_senales_vencidas_el_turno_lee_el_grafo_de_las_semillas() -> None:
    reader, graph, client, pacer, _ = _graph_reader()
    assert _run(reader) is True
    assert [m for m, _ in client.calls] == ["artist.getSimilar", "artist.getTopTags"] * 2
    assert client.calls[0][1] == {"artist": "Artista A", "autocorrect": "1", "limit": "20"}
    assert pacer.priorities == [Priority.P4] * 4
    assert client.had_permit == [True] * 4
    assert [(r[0], r[1], r[2]) for r in graph.records] == [
        ("a", SIMILAR, STATUS_OK), ("a", TAGS, STATUS_OK), ("b", SIMILAR, STATUS_OK), ("b", TAGS, STATUS_OK),
    ]
    assert graph.records[0][4] == "Led Zeppelin"  # el nombre corregido
    assert graph.records[0][5] == NOW + timedelta(days=30)


def test_las_senales_del_usuario_van_antes_que_el_grafo_y_el_total_no_pasa_del_presupuesto() -> None:
    reader, graph, client, _, _ = _graph_reader([_due("recent"), _due("loved_incremental")], calls_per_turn=3)
    assert _run(reader) is True
    assert [m for m, _ in client.calls] == ["user.getLovedTracks", "user.getRecentTracks", "artist.getSimilar"]
    assert len(graph.records) == 1


def test_el_presupuesto_se_agota_sin_leer_el_grafo_si_las_senales_lo_llenan() -> None:
    due = [_due("recent"), _due("loved_incremental")]
    reader, graph, client, _, _ = _graph_reader(due, calls_per_turn=2)
    _run(reader)
    assert len(client.calls) == 2
    assert graph.records == []


def test_un_artista_vigente_no_se_vuelve_a_pedir() -> None:
    graph = FakeGraph()
    graph.cache = {key: {SIMILAR: NOW + timedelta(days=1), TAGS: NOW + timedelta(days=1)} for key in ("a", "b")}
    reader, _, client, _, _ = _graph_reader(graph=graph)
    assert _run(reader) is False
    assert client.calls == []


def test_vacio_se_guarda_como_empty_a_7_dias() -> None:
    reader, graph, _, _, _ = _graph_reader(client_kwargs={"similar": EMPTY_SIMILAR_BODY}, calls_per_turn=1)
    _run(reader)
    assert graph.records == [("a", SIMILAR, STATUS_EMPTY, 0, "Led Zeppelin", NOW + timedelta(days=7))]


def test_artista_desconocido_se_guarda_a_7_dias_y_no_se_repite_en_el_siguiente_turno() -> None:
    unknown = LastFmReadError(LastFmReadErrorKind.UNKNOWN_ENTITY, "artist.getSimilar", 6)
    reader, graph, client, _, _ = _graph_reader(client_kwargs={"similar": unknown}, calls_per_turn=1)
    _run(reader)
    assert graph.records == [("a", SIMILAR, STATUS_UNKNOWN, 0, None, NOW + timedelta(days=7))]
    _run(reader)  # el siguiente turno pasa a otra petición, no repite la desconocida
    assert [r[:2] for r in graph.records] == [("a", SIMILAR), ("a", TAGS)]
    assert [m for m, _ in client.calls] == ["artist.getSimilar", "artist.getTopTags"]


def test_un_error_transitorio_se_aplaza_en_memoria_y_no_se_repite_de_inmediato() -> None:
    boom = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "artist.getSimilar")
    reader, graph, client, _, gate = _graph_reader(client_kwargs={"similar": boom}, calls_per_turn=1)
    _run(reader)
    _run(reader)
    assert graph.records[0][:2] == ("a", TAGS)  # `similar` de A sigue aplazada
    assert [m for m, _ in client.calls] == ["artist.getSimilar", "artist.getTopTags"]
    assert gate.failures == []


def test_un_29_baja_por_la_puerta_y_acaba_el_turno_igual_que_en_las_senales() -> None:
    limited = LastFmReadError(LastFmReadErrorKind.RATE_LIMITED, "artist.getSimilar", 29)
    reader, graph, client, _, gate = _graph_reader(client_kwargs={"similar": limited})
    assert _run(reader) is True
    assert len(client.calls) == 1
    assert [failure.error_code for failure in gate.failures] == [29]
    assert graph.records == []


def test_sin_permiso_no_se_lee_el_grafo() -> None:
    reader, graph, client, pacer, _ = _graph_reader(pacer=FakePacer(0))
    assert _run(reader) is False
    assert pacer.priorities == [Priority.P4]
    assert (client.calls, graph.records) == ([], [])


def test_si_el_vinculo_cambio_se_descarta_y_acaba_el_turno() -> None:
    graph = FakeGraph()
    graph.apply = False
    reader, _, client, _, _ = _graph_reader(graph=graph)
    assert _run(reader) is True
    assert len(client.calls) == 1


def test_sin_almacen_de_grafo_el_turno_es_el_de_siempre() -> None:
    turns = FakeTurns([])
    pacer = FakePacer()
    client = GraphClient(pacer)
    reader = SignalReader(
        turns, FakeSignals(turns), FakeGate(), pacer, client,  # type: ignore[arg-type]
        calls_per_turn=5, idle_seconds=5, clock=lambda: NOW,
    )
    assert _run(reader) is False
    assert client.calls == []


def test_50_errores_6_seguidos_avisan_una_vez_y_sin_nombres(caplog: pytest.LogCaptureFixture) -> None:
    unknown = LastFmReadError(LastFmReadErrorKind.UNKNOWN_ENTITY, "artist.getSimilar", 6)
    seeds = [GraphSeed(f"k{i}", f"NombreSecreto{i}") for i in range(60)]
    reader, graph, _, _, _ = _graph_reader(
        graph=FakeGraph(seeds), client_kwargs={"similar": unknown, "tags": unknown}, calls_per_turn=60
    )
    with caplog.at_level(logging.INFO):
        _run(reader)
    alerts = [r for r in caplog.records if "artist_unknown_streak" in r.getMessage()]
    assert len(alerts) == 1
    assert "NombreSecreto" not in caplog.text
    assert len(graph.records) == 60


def test_cf3_un_dataerror_al_guardar_el_grafo_aplaza_en_memoria_y_no_repite_la_peticion(
    caplog: pytest.LogCaptureFixture,
) -> None:
    graph = FakeGraph()

    async def rejected(guard, work, status, rows, *, queried_name, next_due_at):  # noqa: ANN001, ANN202
        raise DataError("INSERT", {"name": "Led Zeppelin"}, Exception("valor Led Zeppelin"))

    graph.record = rejected  # type: ignore[method-assign]
    reader, _, client, _, _ = _graph_reader(graph=graph, calls_per_turn=1)
    with caplog.at_level(logging.INFO):
        _run(reader)
        _run(reader)
    assert len({(method, params["artist"]) for method, params in client.calls}) == 2  # no repite
    assert "DataError" in caplog.text
    assert "Led Zeppelin" not in caplog.text and "INSERT" not in caplog.text


def test_cf3_la_caida_de_la_base_al_guardar_el_grafo_sigue_subiendo() -> None:
    graph = FakeGraph()

    async def down(guard, work, status, rows, *, queried_name, next_due_at):  # noqa: ANN001, ANN202
        raise OperationalError("INSERT", {}, Exception("caida"))

    graph.record = down  # type: ignore[method-assign]
    reader, _, _, _, _ = _graph_reader(graph=graph)
    with pytest.raises(OperationalError):
        _run(reader)
