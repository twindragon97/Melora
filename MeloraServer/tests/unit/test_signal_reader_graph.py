"""S8: el grafo por artista dentro del turno de señales, con dobles (sin base ni red)."""

from __future__ import annotations

import asyncio
import copy
import logging
from datetime import timedelta

import pytest
from sqlalchemy.exc import DataError, OperationalError

from melora.lastfm.artist_graph import (
    SIMILAR,
    STATUS_EMPTY,
    STATUS_OK,
    STATUS_UNKNOWN,
    TAGS,
    TOP_TRACKS,
    CachedArtist,
    GraphSeed,
)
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
TOP_TRACKS_BODY = {
    "toptracks": {
        "track": [{"name": "Cancion", "@attr": {"rank": "1"}}, {"name": "Otra", "@attr": {"rank": "2"}}],
        "@attr": {"artist": "Led Zeppelin"},
    }
}
EMPTY_SIMILAR_BODY = {"similarartists": {"artist": [], "@attr": {"artist": "Led Zeppelin"}}}
#: Las claves son las de `normalize_name` del nombre: si no, la guarda DM-31 vería un artista movido.
SEEDS = [GraphSeed("a", "a"), GraphSeed("b", "b")]
ZEPPELIN = GraphSeed("led zeppelin", "led zepelin")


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
            key: CachedArtist(row.get(SIMILAR), row.get(TAGS), top_tracks_next_due_at=row.get(TOP_TRACKS))
            for key, row in self.cache.items()
            if key in artist_keys
        }

    async def record(self, guard, work, status, rows, *, queried_name, next_due_at, retry_due_at):  # noqa: ANN001, ANN201
        self.records.append((work.seed.artist_key, work.kind, status, len(rows), queried_name, next_due_at))
        if self.apply:
            self.cache.setdefault(work.seed.artist_key, {})[work.kind] = next_due_at
        return self.apply


class GraphClient(FakeClient):
    def __init__(self, pacer, similar=SIMILAR_BODY, tags=TAGS_BODY, top_tracks=TOP_TRACKS_BODY) -> None:  # noqa: ANN001
        super().__init__(pacer)
        self.similar, self.tags, self.top_tracks = similar, tags, top_tracks
        #: Si es `None`, `@attr.artist` repite el pedido en mayúsculas (misma clave, otra grafía).
        self.corrected_artist: str | None = None

    def read(self, method, params):  # noqa: ANN001, ANN201
        self.had_permit.append(self._pacer.inside)
        self.calls.append((method, params))
        bodies = {"artist.getSimilar": self.similar, "artist.getTopTracks": self.top_tracks}
        body = bodies.get(method, self.tags)
        if isinstance(body, Exception):
            raise body
        return self._with_attr_artist(body, self.corrected_artist or params["artist"].upper())

    @staticmethod
    def _with_attr_artist(body, artist):  # noqa: ANN001, ANN205
        """Copia del cuerpo con el `@attr.artist` que Last.fm habría devuelto para esta petición."""
        copied = copy.deepcopy(body)
        for container in copied.values():
            container["@attr"]["artist"] = artist
        return copied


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
    reader, graph, client, pacer, _ = _graph_reader(calls_per_turn=6)
    assert _run(reader) is True
    assert [m for m, _ in client.calls] == ["artist.getSimilar", "artist.getTopTags", "artist.getTopTracks"] * 2
    assert client.calls[0][1] == {"artist": "a", "autocorrect": "1", "limit": "20"}
    assert pacer.priorities == [Priority.P4] * 6
    assert client.had_permit == [True] * 6
    assert [(r[0], r[1], r[2]) for r in graph.records] == [
        (key, kind, STATUS_OK) for key in ("a", "b") for kind in (SIMILAR, TAGS, TOP_TRACKS)
    ]
    assert graph.records[0][4] == "A"  # el nombre corregido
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
    due = NOW + timedelta(days=1)
    graph.cache = {key: {SIMILAR: due, TAGS: due, TOP_TRACKS: due} for key in ("a", "b")}
    reader, _, client, _, _ = _graph_reader(graph=graph)
    assert _run(reader) is False
    assert client.calls == []


def test_vacio_se_guarda_como_empty_a_7_dias() -> None:
    reader, graph, _, _, _ = _graph_reader(client_kwargs={"similar": EMPTY_SIMILAR_BODY}, calls_per_turn=1)
    _run(reader)
    assert graph.records == [("a", SIMILAR, STATUS_EMPTY, 0, "A", NOW + timedelta(days=7))]


def test_top_tracks_se_pide_con_get_top_tracks_y_sus_filas_llegan_al_almacen() -> None:
    graph = FakeGraph([GraphSeed("a", "a")])
    graph.cache = {"a": {SIMILAR: NOW + timedelta(days=1), TAGS: NOW + timedelta(days=1)}}
    reader, _, client, _, _ = _graph_reader(graph=graph, calls_per_turn=1)
    _run(reader)
    assert client.calls == [("artist.getTopTracks", {"artist": "a", "autocorrect": "1", "limit": "50"})]
    assert graph.records == [("a", TOP_TRACKS, STATUS_OK, 2, "A", NOW + timedelta(days=30))]


@pytest.mark.parametrize("kind", [SIMILAR, TOP_TRACKS])
def test_dm31_un_artista_que_autocorrect_mueve_a_otra_clave_se_guarda_unknown_sin_filas_ni_nombre(kind: str) -> None:
    graph = FakeGraph([ZEPPELIN])
    other = {SIMILAR, TAGS, TOP_TRACKS} - {kind}
    graph.cache = {ZEPPELIN.artist_key: {other_kind: NOW + timedelta(days=1) for other_kind in other}}
    reader, _, client, _, _ = _graph_reader(graph=graph, calls_per_turn=1)
    client.corrected_artist = "Led Zeppelin Tribute"
    _run(reader)
    assert graph.records == [(ZEPPELIN.artist_key, kind, STATUS_UNKNOWN, 0, None, NOW + timedelta(days=7))]


def test_dm31_la_misma_clave_con_otra_grafia_guarda_filas_y_el_nombre_corregido() -> None:
    graph = FakeGraph([ZEPPELIN])
    graph.cache = {ZEPPELIN.artist_key: {SIMILAR: NOW + timedelta(days=1), TAGS: NOW + timedelta(days=1)}}
    reader, _, client, _, _ = _graph_reader(graph=graph, calls_per_turn=1)
    client.corrected_artist = "Led Zeppelin"
    _run(reader)
    assert graph.records == [(ZEPPELIN.artist_key, TOP_TRACKS, STATUS_OK, 2, "Led Zeppelin", NOW + timedelta(days=30))]


def test_dm31_el_log_de_un_artista_movido_lleva_tipo_y_cuenta_sin_nombres(caplog: pytest.LogCaptureFixture) -> None:
    reader, _, client, _, _ = _graph_reader(graph=FakeGraph([ZEPPELIN]), calls_per_turn=3)
    client.corrected_artist = "Otro Artista"
    with caplog.at_level(logging.INFO):
        _run(reader)
    messages = [r.getMessage() for r in caplog.records if "autocorrect_moved" in r.getMessage()]
    assert messages == [
        "signals.autocorrect_moved kind=similar count=1",
        "signals.autocorrect_moved kind=tags count=2",
        "signals.autocorrect_moved kind=top_tracks count=3",
    ]
    assert "Otro Artista" not in caplog.text and "zepelin" not in caplog.text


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
        graph=FakeGraph(seeds), client_kwargs={"similar": unknown, "tags": unknown, "top_tracks": unknown}, calls_per_turn=60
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

    async def rejected(guard, work, status, rows, *, queried_name, next_due_at, retry_due_at):  # noqa: ANN001, ANN202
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

    async def down(guard, work, status, rows, *, queried_name, next_due_at, retry_due_at):  # noqa: ANN001, ANN202
        raise OperationalError("INSERT", {}, Exception("caida"))

    graph.record = down  # type: ignore[method-assign]
    reader, _, _, _, _ = _graph_reader(graph=graph)
    with pytest.raises(OperationalError):
        _run(reader)


# CF5: retroceso por (artista, kind) y semilla estancada --------------------------------------------


def _backoff_reader(similar):  # noqa: ANN001, ANN202
    reader, graph, client, _, _ = _graph_reader(
        graph=FakeGraph([GraphSeed("a", "Artista A")]), client_kwargs={"similar": similar}, calls_per_turn=1
    )
    clock = [NOW]
    reader._clock = lambda: clock[0]  # noqa: SLF001
    return reader, graph, client, clock


def _similar_call_times(reader, client, clock, *, seconds: int) -> list[int]:  # noqa: ANN001
    times: list[int] = []
    for elapsed in range(0, seconds, 30):
        before = len(client.calls)
        _run(reader)
        if any(method == "artist.getSimilar" for method, _ in client.calls[before:]):
            times.append(elapsed)
        clock[0] += timedelta(seconds=30)
    return times


def test_cf5_el_aplazamiento_del_grafo_se_duplica_con_cada_fallo_seguido() -> None:
    boom = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "artist.getSimilar")
    reader, _, client, clock = _backoff_reader(boom)
    times = _similar_call_times(reader, client, clock, seconds=1000)
    assert times == [0, 60, 180, 420, 900]  # huecos de 60, 120, 240 y 480 s


def test_cf5_el_aplazamiento_del_grafo_tiene_techo_de_seis_horas() -> None:
    boom = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "artist.getSimilar")
    reader, _, _, clock = _backoff_reader(boom)
    reader._graph_failures[("a", SIMILAR)] = 40  # noqa: SLF001
    _run(reader)
    assert reader._graph_deferred[("a", SIMILAR)] == clock[0] + timedelta(hours=6)  # noqa: SLF001


def test_cf5_un_exito_limpia_el_retroceso_y_un_29_no_suma() -> None:
    reader, _, _, _ = _backoff_reader(SIMILAR_BODY)
    reader._graph_failures[("a", SIMILAR)] = 2  # noqa: SLF001
    _run(reader)
    assert ("a", SIMILAR) not in reader._graph_failures  # noqa: SLF001
    limited = LastFmReadError(LastFmReadErrorKind.RATE_LIMITED, "artist.getSimilar", 29)
    reader, _, _, _ = _backoff_reader(limited)
    _run(reader)
    assert reader._graph_failures == {}  # noqa: SLF001


def test_cf5_la_semilla_con_tres_fallos_seguidos_se_declara_estancada() -> None:
    boom = LastFmReadError(LastFmReadErrorKind.TRANSIENT, "artist.getSimilar")
    reader, _, client, clock = _backoff_reader(boom)
    assert reader._stalled_seeds() == frozenset()  # noqa: SLF001
    _similar_call_times(reader, client, clock, seconds=190)  # fallos en 0, 60 y 180 s
    assert reader._stalled_seeds() == frozenset({"a"})  # noqa: SLF001


def test_cf5_un_dataerror_al_guardar_un_artista_desconocido_aplaza_en_memoria_y_no_sube() -> None:
    unknown = LastFmReadError(LastFmReadErrorKind.UNKNOWN_ENTITY, "artist.getSimilar", 6)
    reader, graph, _, _ = _backoff_reader(unknown)

    async def rejected(guard, work, status, rows, *, queried_name, next_due_at, retry_due_at):  # noqa: ANN001, ANN202
        raise DataError("INSERT", {}, Exception("x"))

    graph.record = rejected  # type: ignore[method-assign]
    assert _run(reader) is True  # no lanza
    assert ("a", SIMILAR) in reader._graph_deferred  # noqa: SLF001
