"""Lo que la semilla de una radio `on_demand` pide a Last.fm, y su sitio en el turno de señales."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest

from melora.personalization import radio_graph_demand

from melora.lastfm.artist_graph import SIMILAR, TAGS, TOP_TRACKS, GraphSeed, GraphWork
from melora.personalization.batch_plan import seeded_ref
from melora.personalization.graph_provider_access import LASTFM, LISTENBRAINZ
from melora.personalization.profile import Seed
from melora.personalization.scoring import ProviderSimilar
from melora.personalization.radio_graph_demand import radio_graph_work
from melora.personalization.radio_on_demand import OnDemandRadio
from melora.personalization.turn_queue import MixProgress
from melora.worker.signal_reader import SignalReader
from tests.unit.test_signal_reader import NOW, FakeGate, FakePacer, FakeSignals, FakeTurns
from tests.unit.test_signal_reader_graph import FakeGraph, GraphClient

REF = seeded_ref("radio", "on_demand", "queen")
RADIO = OnDemandRadio(REF, Seed("queen", "Queen", 1, can_expand=True))
FILLING = {REF: MixProgress(published=True, filled=0)}
FRESH = NOW + timedelta(days=3)
SIMILAR_GRAPH = {"queen": {"kiss": 0.5, "rush": 0.9}}
NAMES = {"kiss": "Kiss", "rush": "Rush"}


def _pairs(work) -> list[tuple[str, str]]:  # noqa: ANN001
    return [(item.seed.artist_key, item.kind) for item in work]


def test_con_la_semilla_fria_primero_su_similar_y_sus_top_tracks() -> None:
    work = radio_graph_work([RADIO], FILLING, {}, {})
    assert _pairs(work) == [("queen", SIMILAR), ("queen", TOP_TRACKS)]


def test_conocido_el_grafo_los_similares_van_despues_por_match() -> None:
    work = radio_graph_work([RADIO], FILLING, SIMILAR_GRAPH, NAMES)
    assert _pairs(work) == [
        ("queen", SIMILAR), ("queen", TOP_TRACKS), ("rush", TOP_TRACKS), ("kiss", TOP_TRACKS),
    ]


def test_una_radio_llena_no_pide_nada() -> None:
    full = {REF: MixProgress(published=True, filled=50, full=True)}
    assert radio_graph_work([RADIO], full, SIMILAR_GRAPH, NAMES) == ()


def test_los_similares_de_dos_proveedores_van_intercalados_sin_suelo() -> None:
    similar = ProviderSimilar(
        by_provider={
            LASTFM: {"queen": {"kiss": 0.5, "rush": 0.9}},
            LISTENBRAINZ: {"queen": {"zz": 0.7, "aa": 0.6}},
        }
    )
    names = {**NAMES, "zz": "Zz", "aa": "Aa"}

    work = radio_graph_work([RADIO], FILLING, similar, names)

    # Por match global el cuarto sería `aa` antes que `kiss`.
    assert [item.seed.artist_key for item in work if item.kind == TOP_TRACKS] == ["queen", "rush", "zz", "kiss", "aa"]


class _CountingStateStore:
    def __init__(self, *, has_filling_radio: bool) -> None:
        self._has_filling_radio = has_filling_radio

    async def has_filling_radio(self, user_id):  # noqa: ANN001, ANN201
        return self._has_filling_radio

    async def read_state(self, user_id):  # noqa: ANN001, ANN201
        return SimpleNamespace(demand="regeneration")


def _count_snapshot_loads(monkeypatch: pytest.MonkeyPatch, snapshot: object) -> list[object]:
    loads: list[object] = []

    async def load_snapshot(user_id, *, profile_store, snapshot_store):  # noqa: ANN001, ANN202
        loads.append(user_id)
        return None, snapshot

    monkeypatch.setattr(radio_graph_demand, "load_snapshot", load_snapshot)
    return loads


def test_sin_radio_en_llenado_no_se_carga_el_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    loads = _count_snapshot_loads(monkeypatch, None)
    work = asyncio.run(
        radio_graph_demand.radio_graph_for(
            uuid.uuid4(), state_store=_CountingStateStore(has_filling_radio=False), profile_store=None,
            snapshot_store=None,
        )
    )
    assert work == ()
    assert loads == []


def test_con_una_radio_en_llenado_se_pide_lo_mismo_de_siempre(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = SimpleNamespace(
        progress=FILLING, on_demand_radios=[RADIO], similar={}, radio_similar_names={}
    )
    loads = _count_snapshot_loads(monkeypatch, snapshot)
    work = asyncio.run(
        radio_graph_demand.radio_graph_for(
            uuid.uuid4(), state_store=_CountingStateStore(has_filling_radio=True), profile_store=None,
            snapshot_store=None,
        )
    )
    assert _pairs(work) == [("queen", SIMILAR), ("queen", TOP_TRACKS)]
    assert len(loads) == 1


def _reader(demand_calls: list[list[GraphWork]], *, graph: FakeGraph):  # noqa: ANN202
    turns = FakeTurns([])
    pacer = FakePacer()
    client = GraphClient(pacer)

    async def radio_demand(user_id):  # noqa: ANN001, ANN202
        return demand_calls.pop(0) if len(demand_calls) > 1 else demand_calls[0]

    reader = SignalReader(
        turns, FakeSignals(turns), FakeGate(), pacer, client,  # type: ignore[arg-type]
        calls_per_turn=2, idle_seconds=5, clock=lambda: NOW, jitter=lambda: 0.0, graph=graph,
        radio_demand=radio_demand,
    )
    return reader, client


def test_la_semilla_fria_de_la_radio_va_antes_que_las_del_perfil() -> None:
    profile_seed = GraphSeed("a", "a")
    graph = FakeGraph([profile_seed])
    cold = GraphSeed("queen", "Queen")
    demand = [[GraphWork(cold, SIMILAR), GraphWork(cold, TOP_TRACKS)]]
    reader, client = _reader(demand, graph=graph)
    assert asyncio.run(reader.run_turn()) is True
    assert [(method, params["artist"]) for method, params in client.calls] == [
        ("artist.getSimilar", "Queen"),
        ("artist.getTopTracks", "Queen"),
    ]


def test_tras_leer_el_similar_se_vuelve_a_pedir_la_demanda_y_entran_los_similares() -> None:
    graph = FakeGraph([])
    graph.cache["queen"] = {TOP_TRACKS: FRESH}
    cold = GraphSeed("queen", "Queen")
    rush = GraphSeed("rush", "Rush")
    first = [GraphWork(cold, SIMILAR)]
    second = [GraphWork(rush, TOP_TRACKS)]
    reader, client = _reader([first, second], graph=graph)
    asyncio.run(reader.run_turn())
    assert [(method, params["artist"]) for method, params in client.calls] == [
        ("artist.getSimilar", "Queen"),
        ("artist.getTopTracks", "Rush"),
    ]


def test_lo_que_ya_esta_vigente_en_cache_no_se_pide() -> None:
    graph = FakeGraph([])
    graph.cache["queen"] = {SIMILAR: FRESH, TOP_TRACKS: FRESH, TAGS: FRESH}
    cold = GraphSeed("queen", "Queen")
    reader, client = _reader([[GraphWork(cold, SIMILAR), GraphWork(cold, TOP_TRACKS)]], graph=graph)
    assert asyncio.run(reader.run_turn()) is False
    assert client.calls == []
