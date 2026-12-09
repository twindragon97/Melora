"""Guion de medición: lógica pura, recuentos y redacción de la salida. Sin red ni base de datos."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import httpx
import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "measure_m23b.py"
_spec = importlib.util.spec_from_file_location("measure_m23b", _SCRIPT)
m = importlib.util.module_from_spec(_spec)
sys.modules["measure_m23b"] = m
_spec.loader.exec_module(m)

API_KEY = "FAKEKEY0123456789abcdef"
OWN_ARTISTS = [f"Zorbax Único {i}" for i in range(12)]
OWN_TITLES = [f"Canción Secreta {i}" for i in range(30)]
FOREIGN_NAMES = [f"Ajeno Forastero {i}" for i in range(40)]
ADJACENT_NAMES = [f"Adyacente Oculto {i}_{n}" for i in range(12) for n in range(6)]
SECRET_TEXTS = [*OWN_ARTISTS, *OWN_TITLES, *FOREIGN_NAMES, *ADJACENT_NAMES, API_KEY]


def _snapshot() -> "m.Snapshot":
    snapshot = m.Snapshot()
    for index, name in enumerate(OWN_ARTISTS):
        key = f"key{index}"
        snapshot.top_artists.append(m.ArtistSignal(key, name, 100 - index))
        snapshot.similar[key] = {f"sim{index}_{n}": 0.5 for n in range(6)}
        snapshot.similar_names.update({f"sim{index}_{n}": f"Adyacente Oculto {index}_{n}" for n in range(6)})
        snapshot.tags[key] = {"seen live": ("seen live", 100), "shoegaze": ("Shoegaze", 80), "dream pop": ("dream pop", 60)}
    for index, title in enumerate(OWN_TITLES):
        track = m.TrackSignal(f"key{index % 12}", f"t{index}", OWN_ARTISTS[index % 12], title)
        snapshot.top_tracks.append(track)
        if index % 3 == 0:
            snapshot.loved.append(track)
        snapshot.known_tracks.add((track.artist_key, track.title_key))
    return snapshot


class FakeLastFm:
    def __init__(self) -> None:
        self.errors = m.Counter()
        self.calls: list[str] = []

    async def get(self, method, **params):
        self.calls.append(method)
        if method == "artist.getTopTracks":
            rows = [{"name": f"{FOREIGN_NAMES[n % 40]} (Live)" if n % 7 == 0 else OWN_TITLES[n % 30], "mbid": "x", "@attr": {"rank": str(n)}} for n in range(50)]
            return m.Reply(200, {"toptracks": {"track": rows, "@attr": {"total": "900"}}})
        if method == "track.getSimilar":
            number = sum(self.calls_of(method)) % 3
            if number == 0:
                return m.Reply(200, {"similartracks": {"track": []}})
            if number == 1:
                return m.Reply(404, {"error": 6, "message": "no debe salir"})
            rows = [{"name": FOREIGN_NAMES[n], "artist": {"name": FOREIGN_NAMES[n + 1]}, "match": "0.5"} for n in range(12)]
            return m.Reply(200, {"similartracks": {"track": rows}})
        if method == "track.getInfo":
            return m.Reply(200, {"track": {"name": "x", "duration": "215000"}})
        return m.Reply(200, {"tracks": {"track": [{"name": FOREIGN_NAMES[0], "artist": {"name": FOREIGN_NAMES[1]}, "duration": "200"}]}})

    def calls_of(self, method):
        return [1 for call in self.calls if call == method]


async def _resolve(case, artist, title, duration_s=None):
    return m.ResolveSample(case, "resolved_auto" if len(title) % 2 else "needs_choice", "high", 3)


async def _years(pairs):
    return {pair: 2018 for index, pair in enumerate(pairs) if index % 2}


def _deps(lines, lastfm=None, resolve=_resolve):
    return m.Deps(_snapshot(), lastfm or FakeLastFm(), resolve, _years, lines.append, "melora")


# ---- lógica pura ----------------------------------------------------------------------------------


def test_markers_and_year_bands() -> None:
    assert m.title_markers("Song (Live at Wembley)") == {"directo"}
    assert m.title_markers("Song - 2011 Remaster feat. Someone") == {"remaster", "feat"}
    assert m.title_markers("Song") == frozenset()
    assert m.looks_unwanted_for_deep_cuts("Song (Acoustic)")
    assert not m.looks_unwanted_for_deep_cuts("Song feat. Alguien")
    assert [m.year_band(y) for y in (None, 2014, 2015, 2019, 2020)] == [
        "desconocida", "antes de 2015", "2015-2019", "2015-2019", "2020 en adelante"
    ]


def test_picking_and_percentages() -> None:
    assert m.pick_evenly(list(range(100)), 3) == [0, 50, 99] or m.pick_evenly(list(range(100)), 3)[0] == 0
    assert len(m.pick_evenly(list(range(100)), 10)) == 10
    assert m.pick_evenly([1, 2], 5) == [1, 2]
    assert m.pick_big_medium_small([1, 2, 3, 4, 5]) == [1, 3, 5]
    assert m.pct(1, 3) == "33%" and m.pct(0, 0) == "n/a"


def _two_clusters():
    graph, seeds = {}, []
    for prefix in ("a", "b"):
        for i in range(1, 4):
            key = f"{prefix}{i}"
            others = {f"{prefix}{j}": 0.8 for j in range(1, 4) if j != i}
            graph[key] = {**others, **{f"{prefix}x{n}": 0.5 for n in range(3)}}
            seeds.append(m.Seed(key, 10.0))
    return seeds, graph


def test_grouping_splits_two_clusters_and_threshold_can_merge_nothing() -> None:
    seeds, graph = _two_clusters()
    grouping = m.group_seeds(seeds, graph, 0.25)
    assert grouping.final_sizes == (3, 3) and grouping.clear_groups == 2
    assert m.group_seeds(seeds, graph, 0.99).clear_groups == 2
    assert m.group_seeds([], graph, 0.25).final_sizes == ()


def test_grouping_without_graph_falls_into_one_group() -> None:
    seeds = [m.Seed("p", 3.0), m.Seed("q", 1.0)]
    grouping = m.group_seeds(seeds, {}, 0.25)
    assert grouping.final_sizes == (2,) and grouping.seeds_without_graph == 2


def test_similar_counts_by_floor() -> None:
    graph = {"s": {"a": 0.9, "b": 0.3, "c": 0.12}, "t": {"a": 0.5, "d": 0.05}}
    seeds = [m.Seed("s", 1.0), m.Seed("t", 1.0)]
    assert m.similar_counts(seeds, graph, {"a"}, 0.10) == (3, 2)
    assert m.similar_counts(seeds, graph, {"a"}, 0.25) == (2, 1)
    assert m.similar_counts(seeds, graph, set(), 0.46) == (1, 1)


def test_choose_tags_weights_and_denylist() -> None:
    tags = {"s": {"seen live": ("seen live", 100), "rock": ("rock", 10), "pop": ("pop", 90)}, "t": {"rock": ("rock", 50)}}
    chosen = m.choose_tags({"s": 1.0, "t": 2.0}, tags, count=2)
    assert [name for name, _ in chosen] == ["rock", "pop"]
    assert "seen live" in m.top_tags_unfiltered({"s": 1.0}, tags)


def test_tally_similar_counts_and_criteria() -> None:
    def outcome(source, kind, rows, year="desconocida", markers=frozenset()):
        return m.SimilarOutcome(source, kind, rows, markers, year)

    outcomes = [
        outcome("top_track", "rich", 12), outcome("top_track", "rich", 20), outcome("top_track", "few", 4),
        outcome("top_track", "empty", 0, "2015-2019", frozenset({"directo"})),
        outcome("loved", "rich", 11), outcome("loved", "error", 0), outcome("loved", "empty", 0),
    ]
    text = "\n".join(m.tally_similar(outcomes))
    assert "[top_track] total=4 con>=10=2 con1-9=1 vacías_200=1 error=0 media_filas=9.0" in text
    assert "[loved] total=3 con>=10=1 con1-9=0 vacías_200=1 error=1" in text
    assert "global=43%" in text and "criterio 1 (global >= 70 %): NO CUMPLE" in text
    assert "NO (desconocida pasa del 50 %)" in text  # solo `loved`: 1 vacía desconocida de 1
    assert "directo=1" in text


def test_tally_resolutions_h_ignores_transient_failures() -> None:
    samples = [
        m.ResolveSample("c", "resolved_auto", "high", 2), m.ResolveSample("c", "needs_choice", "medium", 4),
        m.ResolveSample("c", "transient_failure", "ninguna", 1), m.ResolveSample("c", "resolved_auto", "high", 3),
    ]
    text = "\n".join(m.tally_resolutions(samples, "c", exact_s=3, tolerated_s=15))
    assert "fallos_transitorios=1 (H se calcula sobre 3)" in text
    assert "H_A(resuelta en automático)=67%" in text and "media=2.5 máx=4" in text


def _scored(*, title=30, artists=25, video=5, degradations=("duration_unknown",), video_id="v", duration_s=None):
    from melora.matching.models import ScoreBreakdown, ScoredCandidate, Stage, Band
    from melora.providers.catalog import CandidateTrack

    return ScoredCandidate(
        CandidateTrack(video_id=video_id, title="t", duration_s=duration_s),
        ScoreBreakdown(title_core=title, artists=artists, video_type=video),
        Band.MEDIUM, Stage.SEARCH, tuple(degradations),
    )


def _weights():
    from melora.matching.settings import MatchingSettings

    return MatchingSettings().weights


def test_rule_b_accepts_only_exact_title_full_artists_official_audio_and_only_unknown_duration() -> None:
    weights = _weights()
    assert m.rule_b_verdict([_scored()], weights) == "aceptado"
    assert m.rule_b_verdict([], weights) == "no"
    assert m.rule_b_verdict([_scored(title=20)], weights) == "no"
    assert m.rule_b_verdict([_scored(artists=10)], weights) == "no"
    assert m.rule_b_verdict([_scored(video=0)], weights) == "no"
    assert m.rule_b_verdict([_scored(degradations=("duration_unknown", "not_official_audio"))], weights) == "no"
    assert m.rule_b_verdict([_scored(degradations=())], weights) == "no"


def test_rule_b_tie_with_second_candidate_is_counted_apart() -> None:
    weights = _weights()
    assert m.rule_b_verdict([_scored(video_id="a"), _scored(video_id="b")], weights) == "empate"
    assert m.rule_b_verdict([_scored(video_id="a"), _scored(video_id="b", artists=10)], weights) == "aceptado"
    # un empate sólo se cuenta si el mejor pasaba la regla
    assert m.rule_b_verdict([_scored(title=20), _scored(title=20)], weights) == "no"


def test_lastfm_duration_classifies_ms_to_rounded_seconds_empty_and_error() -> None:
    def info(duration):
        return m.Reply(200, {"track": {"name": "x", "duration": duration}})

    assert m.lastfm_duration(info("215600")) == ("con", 216)
    assert m.lastfm_duration(info("0")) == ("vacia", None)
    assert m.lastfm_duration(info("")) == ("vacia", None)
    assert m.lastfm_duration(m.Reply(200, {"track": {"name": "x"}})) == ("vacia", None)
    assert m.lastfm_duration(m.Reply(200, {"error": 6, "message": "no"})) == ("error", None)
    assert m.lastfm_duration(m.Reply(404, {})) == ("error", None)
    assert m.lastfm_duration(None) == ("error", None)


def test_tally_reports_h_a_h_b_tie_duration_and_b_error_without_transients() -> None:
    def sample(state, kind, verdict="no", diff=None, degradations=(), calls=2):
        return m.ResolveSample("c", state, "high", calls, kind, degradations, verdict, diff)

    samples = [
        sample("resolved_auto", "con", "aceptado", 1),
        sample("resolved_auto", "con", "aceptado", 10),
        sample("needs_choice", "con", "aceptado", 40, ("duration_not_exact",)),
        sample("needs_choice", "vacia", "aceptado", None, ("duration_unknown",)),
        sample("needs_choice", "error", "empate"),
        sample("transient_failure", "con", "aceptado", 99),
    ]
    text = "\n".join(m.tally_resolutions(samples, "c", exact_s=3, tolerated_s=15))
    assert "duración de Last.fm (track.getInfo): con=4 vacía=1 error=1" in text
    assert "H_A(resuelta en automático)=40%" in text  # 2 de 5 válidos
    assert "H_A sólo con duración de Last.fm=67% (válidos con duración=3)" in text
    assert "duration_not_exact=1" in text and "duration_unknown=1" in text
    assert "H_B=80% aceptados=4 empate=1 (sobre 5 válidos)" in text
    assert "n=3): difieren más de 3 s=2 más de 15 s=1" in text


def test_rows_with_duration_counts_only_positive_numbers() -> None:
    rows = [{"duration": "200"}, {"duration": "0"}, {"duration": ""}, {}, {"duration": "x"}, {"duration": 5}]
    assert m.rows_with_duration(rows) == 2


async def test_provider_memory_serves_identical_calls_without_waiting_or_counting() -> None:
    class Inner:
        def __init__(self):
            self.real = 0

        async def search_tracks(self, query, limit=5):
            self.real += 1
            return [query, limit]

    now, sleeps = [0.0], []

    async def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    inner = Inner()
    provider = m.CountingThrottledProvider(inner, interval=5.0, sleep=sleep, clock=lambda: now[0])
    assert await provider.search_tracks("a", limit=3) == ["a", 3]
    assert await provider.search_tracks("a", limit=3) == ["a", 3]
    await provider.search_tracks("b", limit=3)
    assert inner.real == 2 and provider.calls == 2 and sleeps == [5.0]


def test_build_snapshot_aggregates_signals() -> None:
    def row(kind, artist, title_key="", title=None, playcount=0, event_at=None):
        return {"kind": kind, "artist_key": artist, "title_key": title_key, "artist_name": artist.upper(),
                "title": title, "playcount": playcount, "event_at": event_at}

    snapshot = m.build_snapshot([
        row("top_artist", "a", playcount=5), row("top_artist", "a", playcount=9), row("top_artist", "b", playcount=7),
        row("recent_artist", "c"), row("top_track", "a", "t1", "T1", 3), row("top_track", "a", "t1", "T1", 8),
        row("loved", "b", "t2", "T2"), row("recent_track", "c", "t3", "T3"),
    ])
    assert [(a.key, a.playcount) for a in snapshot.top_artists] == [("a", 9), ("b", 7)]
    assert snapshot.known_artists == {"a", "b", "c"}
    assert snapshot.known_tracks == {("a", "t1"), ("b", "t2"), ("c", "t3")}
    assert len(snapshot.top_tracks) == 1 and len(snapshot.loved) == 1


# ---- tuberías ------------------------------------------------------------------------------------


async def test_throttled_provider_spaces_and_counts_calls() -> None:
    class Inner:
        async def search_tracks(self, query):
            return 1

        value = 7

    now, sleeps = [0.0], []

    async def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    provider = m.CountingThrottledProvider(Inner(), interval=5.0, sleep=sleep, clock=lambda: now[0])
    await provider.search_tracks("a")
    await provider.search_tracks("b")
    assert provider.calls == 2 and provider.value == 7 and sleeps == [5.0]


async def test_lastfm_client_retries_once_counts_errors_and_never_prints_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"error": 29, "message": "secreto-que-no-sale"})

    now, sleeps = [0.0], []

    async def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = m.LastFmClient(http, API_KEY, sleep=sleep, clock=lambda: now[0])
        reply = await client.get("track.getSimilar", artist="a", track="b")
        again = await client.get("track.getSimilar", artist="a", track="b")
    assert reply is again and reply.error_code == 29
    assert len(seen) == 2 and client.errors == {"lastfm:29": 2}
    assert sleeps and all(s >= 1.0 for s in sleeps)
    assert all(API_KEY not in key for key in client.errors)


async def test_lastfm_client_stops_at_deadline() -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))) as http:
        client = m.LastFmClient(http, API_KEY, sleep=lambda s: _noop(), clock=lambda: 10.0, deadline=5.0)
        with pytest.raises(m.DeadlineReached):
            await client.get("artist.getTopTracks", artist="x")


async def _noop():
    return None


def test_plan_maps_4_to_3() -> None:
    assert m.plan(None) == [1, 2, 3, 5, 6, 7]
    assert m.plan(4) == [3] and m.plan(7) == [7]


async def test_full_run_prints_no_artist_or_track_names_nor_key() -> None:
    lines: list[str] = []
    code = await m.run_all(_deps(lines), None)
    text = "\n".join(lines)
    assert code == 0
    assert "RESUMEN (copiar y pegar)" in text and "M7 " in text and "M3 y M4" in text
    leaked = [secret for secret in SECRET_TEXTS if secret in text]
    assert leaked == []
    assert "Shoegaze" in text  # las etiquetas sí salen (medición 6)
    assert "no debe salir" not in text


async def test_a_failing_measurement_does_not_stop_the_rest() -> None:
    lines: list[str] = []

    async def broken(case, artist, title, duration_s):
        raise RuntimeError("detalle-con-nombre " + artist)

    code = await m.run_all(_deps(lines, resolve=broken), None)
    text = "\n".join(lines)
    assert code == 1
    assert "M3 FALLÓ (RuntimeError)" in text and "M5 " in text and "M7 " in text
    assert "detalle-con-nombre" not in text


async def test_solo_runs_only_that_measurement() -> None:
    lines: list[str] = []
    lastfm = FakeLastFm()
    await m.run_all(_deps(lines, lastfm), 5)
    assert lastfm.calls == [] and any(line.startswith("M5 ") for line in lines)
    assert not any(line.startswith("M1 ") for line in lines)


async def test_m3_adjacent_case_uses_artist_top_tracks_and_never_track_get_similar() -> None:
    lines: list[str] = []
    lastfm = FakeLastFm()
    deps = _deps(lines, lastfm)
    deps.snapshot.similar_names["sim0_0"] = "Adyacente Oculto 0_0"
    deps.snapshot.known_artists.add("sim0_1")
    candidates = m.adjacent_candidates(deps.snapshot)
    assert "sim0_1" not in candidates and len(candidates) == 71
    pairs = await m.pick_adjacent_unheard(deps, 50)
    assert len(pairs) == 50 and len({artist for artist, _ in pairs}) == 25
    assert set(lastfm.calls) == {"artist.getTopTracks"}
    report = "\n".join(await m.measure_3_and_4(deps))
    assert "track.getSimilar" not in lastfm.calls
    assert "[adyacentes_no_escuchadas] resoluciones=50" in report


def test_years_query_falls_back_to_release_year_first() -> None:
    assert "COALESCE(album.release_year, EXTRACT(YEAR FROM album.release_date)" in m._SELECT_YEARS
