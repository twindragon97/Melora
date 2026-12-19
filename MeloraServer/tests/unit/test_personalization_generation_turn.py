"""Ejecutor de un turno de generación, con dobles en memoria."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from melora.personalization import generation_turn
from melora.personalization.batch_plan import DAILY, MixRef, PlannedMix, seeded_ref
from melora.personalization.candidate_memory import Seconds, Unqueried
from melora.personalization.profile import Profile, Seed
from melora.personalization.candidate_resolver import CandidateOutcome
from melora.personalization.candidate_resolver import CandidateOutcomeKind as Kind
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.generation_snapshot_store import GenerationSnapshot
from melora.personalization.generation_state_store import (
    DEMAND_INITIAL,
    DEMAND_NONE,
    DEMAND_REGENERATION,
    MIX_TURN_INTERVAL,
    ClaimedTurn,
    GenerationState,
)
from melora.personalization.generation_turn import GenerationTurnRunner
from melora.personalization.graph_provider_access import GRAPH_CAPABILITIES, GRAPH_PROVIDERS, SIMILAR_ARTISTS
from melora.personalization.mix_publisher_store import PublishResult
from melora.personalization.turn_logic import OUTCOME_AWAITING_DURATION, OUTCOME_PROVIDER_DOWN
from melora.personalization.turn_queue import MixProgress

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
USER = uuid.uuid4()
REF = (DAILY, 1)


class FakeState:
    def __init__(self, claimed: ClaimedTurn | None, state: GenerationState) -> None:
        self.claimed, self.state, self.recorded = claimed, state, []

    async def claim_next(self):
        return self.claimed

    async def read_state(self, user_id):
        return self.state

    async def record_turn(self, guard, outcome, **kwargs):
        self.recorded.append((guard.user_id, outcome, kwargs))


class FakeProfile:
    async def read_use_listening_history(self, user_id):
        return True

    async def load_profile(self, user_id):
        # Con alguna semilla el plan es fiable y el borrado de sembrados vencidos corre.
        return Profile(seeds=(Seed("a", "Artist a", 10, True),), known_tracks=frozenset(), track_familiarity={})


class FakeSnapshot:
    def __init__(self, snapshot: GenerationSnapshot) -> None:
        self.snapshot = snapshot

    async def load(self, user_id, profile, *, use_listening_history):
        return self.snapshot


class FakeMemory:
    def __init__(self, catalog: dict, durations: dict) -> None:
        self.catalog, self._durations = catalog, durations

    async def decided(self, keys):
        return {}

    async def exact_catalog_matches(self, keys):
        return {key: self.catalog[key] for key in keys if key in self.catalog}

    async def durations(self, keys, *, readable, preferred=None):
        # Como el almacén real: una entrada por clave pedida.
        return {key: self._durations.get(key, Unqueried()) for key in keys}


class FakePublisher:
    def __init__(self, result: PublishResult | None = None) -> None:
        self.calls = []
        self.presentations = {}
        self.result = result

    def _result(self, track_ids):
        return self.result or PublishResult(True, uuid.uuid4(), len(track_ids))

    async def publish_initial(self, guard, ref, track_ids, *, jitter_fraction, presentation=None):
        self.calls.append(("initial", ref, tuple(track_ids)))
        self.presentations[ref] = presentation
        return self._result(track_ids)

    async def publish_regeneration(self, guard, ref, track_ids, *, jitter_fraction, presentation=None):
        self.calls.append(("regeneration", ref, tuple(track_ids)))
        self.presentations[ref] = presentation
        return self._result(track_ids)

    async def append(self, guard, ref, track_ids):
        self.calls.append(("append", ref, tuple(track_ids)))
        return self._result(track_ids)

    async def remove_surplus_daily(self, guard, keep_slots):
        self.calls.append(("remove_surplus_daily", tuple(keep_slots)))
        return ()

    async def remove_departed_seeded(self, guard, keep):
        self.calls.append(("remove_departed_seeded", tuple(keep)))
        return ()

    async def defer_overdue_regenerations(self, guard, delay):
        self.calls.append(("defer_overdue", delay))
        return 0


def keys_of(artist: str, count: int) -> list[tuple[str, str]]:
    return [(artist, f"t{n}") for n in range(count)]


def build(
    monkeypatch: pytest.MonkeyPatch,
    *,
    keys: list[tuple[str, str]],
    named_artists: tuple[str, ...] = ("a",),
    in_catalog: int = 0,
    durations: bool = True,
    resolve=None,
    claimed: bool = True,
    publish_result: PublishResult | None = None,
    signal_names: dict | None = None,
    ref: MixRef = REF,
    similar_graph: bool = True,
    duration_fetchable: tuple[str, ...] | None = None,
) -> tuple[GenerationTurnRunner, FakeState, FakePublisher, list]:
    planned = (PlannedMix(ref, tuple(keys)),)
    monkeypatch.setattr(generation_turn, "plan_batch", lambda *args, **kwargs: planned)
    top_tracks = {}
    for artist, title_key in keys:
        top_tracks.setdefault(artist, []).append(TopTrack(f"Title {title_key}", title_key, 1))
    snapshot = GenerationSnapshot(
        similar={},
        top_tracks={artist: tuple(tracks) for artist, tracks in top_tracks.items()},
        discovery_excluded=frozenset(),
        recent_tracks={},
        recent_artists=frozenset(),
        published_tracks={},
        progress={},
        artist_names={artist: f"Artist {artist}" for artist in named_artists},
        signal_names=signal_names or {},
        contributing={SIMILAR_ARTISTS: ("lastfm",)} if similar_graph else {},
        **(
            {}
            if duration_fetchable is None
            else {"fetchable": {**dict.fromkeys(GRAPH_CAPABILITIES, GRAPH_PROVIDERS), "track_duration": duration_fetchable}}
        ),
    )
    catalog = {key: uuid.uuid4() for key in keys[:in_catalog]}
    duration_map = {key: Seconds(200) for key in keys} if durations else {}
    state = FakeState(
        ClaimedTurn(USER, "user-key", 0) if claimed else None, GenerationState(DEMAND_INITIAL, 0, False)
    )
    publisher = FakePublisher(publish_result)
    seen: list[generation_turn.MixCandidate] = []

    async def default_resolve(candidate, *, jitter_fraction):
        seen.append(candidate)
        return CandidateOutcome(Kind.RESOLVED, uuid.uuid4())

    async def recording(candidate, *, jitter_fraction):
        seen.append(candidate)
        return await resolve(candidate, jitter_fraction=jitter_fraction)

    runner = GenerationTurnRunner(
        state_store=state,
        profile_store=FakeProfile(),
        snapshot_store=FakeSnapshot(snapshot),
        memory_store=FakeMemory(catalog, duration_map),
        publisher=publisher,
        resolve=default_resolve if resolve is None else recording,
        jitter=lambda: 0.0,
        clock=lambda: NOW,
    )
    return runner, state, publisher, seen


async def test_no_claimed_user_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, state, publisher, seen = build(monkeypatch, keys=keys_of("a", 16), claimed=False)

    assert await runner.run_once() is False
    assert state.recorded == [] and publisher.calls == [] and seen == []


async def test_happy_turn_publishes_initial_with_twelve_or_more(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, state, publisher, seen = build(monkeypatch, keys=keys_of("a", 16), in_catalog=4)

    assert await runner.run_once() is True

    assert len(seen) == 10  # tope de resoluciones por turno
    assert seen[0].artist_name == "Artist a" and seen[0].title == "Title t4"
    (op, ref, track_ids), = publisher.calls
    assert (op, ref) == ("initial", REF) and len(track_ids) >= 12
    (user_id, outcome, kwargs), = state.recorded
    assert (user_id, outcome) == (USER, "published")
    assert kwargs["counts_toward_cycle"] is True
    assert kwargs["next_not_before"] == NOW + MIX_TURN_INTERVAL


async def test_no_budget_stops_and_records_budget_exhausted(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_budget(candidate, *, jitter_fraction):
        return CandidateOutcome(Kind.NO_BUDGET)

    runner, state, publisher, seen = build(monkeypatch, keys=keys_of("a", 16), resolve=no_budget)

    await runner.run_once()

    assert len(seen) == 1 and publisher.calls == []
    assert state.recorded[0][1] == "budget_exhausted"


async def test_all_unqueried_records_awaiting_duration_without_counting(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, state, publisher, seen = build(monkeypatch, keys=keys_of("a", 16), durations=False)

    await runner.run_once()

    assert seen == [] and publisher.calls == []
    (_, outcome, kwargs), = state.recorded
    assert outcome == OUTCOME_AWAITING_DURATION
    assert kwargs["counts_toward_cycle"] is False
    assert kwargs["demand_after"] == DEMAND_INITIAL


async def test_unqueried_with_no_provider_to_ask_does_not_wait_for_durations(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, state, publisher, seen = build(
        monkeypatch, keys=keys_of("a", 16), durations=False, duration_fetchable=()
    )

    await runner.run_once()

    (_, outcome, _), = state.recorded
    assert outcome != OUTCOME_AWAITING_DURATION
    assert seen == [] and publisher.calls == []


async def test_unqueried_with_a_provider_to_ask_still_waits_for_durations(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, state, _, _ = build(
        monkeypatch, keys=keys_of("a", 16), durations=False, duration_fetchable=("listenbrainz",)
    )

    await runner.run_once()

    assert state.recorded[0][1] == OUTCOME_AWAITING_DURATION


async def test_exception_mid_turn_still_records_and_reraises(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(candidate, *, jitter_fraction):
        raise RuntimeError("provider exploded")

    runner, state, _, _ = build(monkeypatch, keys=keys_of("a", 16), resolve=boom)

    with pytest.raises(RuntimeError):
        await runner.run_once()

    (user_id, outcome, kwargs), = state.recorded
    assert (user_id, outcome) == (USER, OUTCOME_PROVIDER_DOWN)
    assert kwargs["counts_toward_cycle"] is False
    assert kwargs["demand_after"] == DEMAND_INITIAL
    assert kwargs["next_not_before"] == NOW + MIX_TURN_INTERVAL


async def test_candidate_without_name_is_not_resolved(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = keys_of("nameless", 3) + keys_of("a", 16)
    runner, _, _, seen = build(monkeypatch, keys=keys, named_artists=("a",))

    await runner.run_once()

    assert seen and all(candidate.key[0] == "a" for candidate in seen)


async def test_demand_none_at_the_end_removes_surplus_daily(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, state, publisher, seen = build(monkeypatch, keys=keys_of("a", 12), in_catalog=12)

    await runner.run_once()

    assert seen == []
    assert state.recorded[0][2]["demand_after"] == DEMAND_NONE
    assert ("remove_surplus_daily", (1,)) in publisher.calls
    assert ("remove_departed_seeded", ()) in publisher.calls


async def test_unreadable_similar_graph_keeps_the_surplus_daily(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, state, publisher, _ = build(monkeypatch, keys=keys_of("a", 12), in_catalog=12, similar_graph=False)

    await runner.run_once()

    assert state.recorded[0][2]["demand_after"] == DEMAND_NONE
    assert not any(call[0] == "remove_surplus_daily" for call in publisher.calls)


async def test_departed_seeded_cleanup_does_not_need_a_publishable_daily(monkeypatch: pytest.MonkeyPatch) -> None:
    # Sólo hay un Artist mix publicable: no hay Daily que conservar, pero el sembrado que salió se limpia (R-sG3 b).
    ref = seeded_ref("artist", "system", "a")
    runner, state, publisher, _ = build(monkeypatch, keys=keys_of("a", 12), in_catalog=12, ref=ref)

    await runner.run_once()

    assert state.recorded[0][2]["demand_after"] == DEMAND_NONE
    assert not any(call[0] == "remove_surplus_daily" for call in publisher.calls)
    assert ("remove_departed_seeded", (("artist", "a"),)) in publisher.calls


async def test_known_track_named_only_by_user_signals_is_resolved(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = keys_of("a", 3) + [("known", "song")]
    runner, _, _, seen = build(
        monkeypatch, keys=keys, signal_names={("known", "song"): ("Known Artist", "Known Song")}
    )

    await runner.run_once()

    assert ("Known Artist", "Known Song") in {(c.artist_name, c.title) for c in seen}


async def test_changed_guard_does_not_record_published_nor_keep_publishing(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, state, publisher, _ = build(
        monkeypatch, keys=keys_of("a", 12), in_catalog=12, publish_result=PublishResult(False, link_lost=True)
    )

    await runner.run_once()

    (_, outcome, kwargs), = state.recorded
    assert outcome != "published" and kwargs["counts_toward_cycle"] is False
    assert kwargs["demand_after"] == DEMAND_INITIAL
    assert [call[0] for call in publisher.calls] == ["initial"]  # ni `remove_surplus_daily`


async def test_deleted_mix_is_not_taken_for_a_changed_link(monkeypatch: pytest.MonkeyPatch) -> None:
    """`published=False` sin `mix_id` y sin `link_lost` es un mix borrado; el turno sigue."""
    runner, state, publisher, _ = build(
        monkeypatch, keys=keys_of("a", 12), in_catalog=12, publish_result=PublishResult(False)
    )

    await runner.run_once()

    assert state.recorded[0][2]["demand_after"] == DEMAND_NONE  # llegó al final del turno, no abortó
    assert ("remove_surplus_daily", (1,)) in publisher.calls


async def test_publish_that_added_nothing_is_not_recorded_as_published(monkeypatch: pytest.MonkeyPatch) -> None:
    """Había acciones planificadas pero el publicador no escribió nada nuevo."""
    runner, state, publisher, _ = build(
        monkeypatch, keys=keys_of("a", 12), in_catalog=12, publish_result=PublishResult(False)
    )

    await runner.run_once()

    assert publisher.calls[0][0] == "initial"
    assert state.recorded[0][1] != "published"


async def test_ten_attempts_without_publishing_record_attempt_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Agotar los 10 intentos (aquí todos `TRANSIENT`) no es `no_candidates`."""

    async def transient(candidate, *, jitter_fraction):
        return CandidateOutcome(Kind.TRANSIENT)

    runner, state, publisher, seen = build(monkeypatch, keys=keys_of("a", 16), resolve=transient)

    await runner.run_once()

    assert len(seen) == 10 and publisher.calls == []
    assert state.recorded[0][1] == "attempt_limit"
    assert state.recorded[0][2]["counts_toward_cycle"] is True


class FakeRecommendations:
    async def tracks_with_audio(self, track_ids):
        raise RuntimeError("quick picks exploded")


async def test_failure_renewing_recommendations_after_publishing_does_not_become_provider_down(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """La publicación ya está confirmada; el fallo posterior se registra y el turno cuenta lo publicado."""
    runner, state, publisher, _ = build(monkeypatch, keys=keys_of("a", 12), in_catalog=12)
    runner._recommendation_store = FakeRecommendations()

    with caplog.at_level("ERROR"):
        assert await runner.run_once() is True

    assert [call[0] for call in publisher.calls][0] == "initial"
    (_, outcome, kwargs), = state.recorded
    assert outcome == "published"
    assert kwargs["demand_after"] == DEMAND_NONE
    assert any("RuntimeError" in record.getMessage() for record in caplog.records)
    assert not any("quick picks exploded" in record.getMessage() for record in caplog.records)


class RecordingRecommendations:
    def __init__(self) -> None:
        self.because_saves: list[tuple] = []

    async def tracks_with_audio(self, track_ids):
        return set()

    async def previous_quick_picks(self, user_id):
        return ()

    async def save_quick_picks(self, guard, picks):
        return True

    async def artist_plays_30d(self, user_id, since, *, use_listening_history):
        return {}

    async def previous_because_seed(self, user_id):
        return None

    async def save_because(self, guard, artist_key, artist_name, albums):
        self.because_saves.append((artist_key, artist_name, tuple(albums)))
        return True


@pytest.mark.parametrize(("similar_graph", "expected_saves"), [(False, 0), (True, 1)])
async def test_because_is_only_renewed_when_the_similar_graph_is_readable(
    monkeypatch: pytest.MonkeyPatch, similar_graph: bool, expected_saves: int
) -> None:
    runner, state, _, _ = build(monkeypatch, keys=keys_of("a", 12), in_catalog=12, similar_graph=similar_graph)
    recommendations = RecordingRecommendations()
    runner._recommendation_store = recommendations

    await runner.run_once()

    assert state.recorded[0][1] == "published"
    assert len(recommendations.because_saves) == expected_saves


class CountingRecommendations(RecordingRecommendations):
    def __init__(self) -> None:
        super().__init__()
        self.quick_picks_saves = 0

    async def save_quick_picks(self, guard, picks):
        self.quick_picks_saves += 1
        return True


@pytest.mark.parametrize(("similar_graph", "expected_saves"), [(False, 0), (True, 1)])
async def test_quick_picks_are_only_renewed_when_the_similar_graph_is_readable(
    monkeypatch: pytest.MonkeyPatch, similar_graph: bool, expected_saves: int
) -> None:
    # Un Daily nuevo (`initial`) alcanza la rama de renovación; sin grafo ésta no debe vaciar las Quick picks.
    runner, state, publisher, _ = build(
        monkeypatch, keys=keys_of("a", 12), in_catalog=12, similar_graph=similar_graph
    )
    recommendations = CountingRecommendations()
    runner._recommendation_store = recommendations

    await runner.run_once()

    assert publisher.calls[0][0] == "initial"
    assert recommendations.quick_picks_saves == expected_saves


@pytest.mark.parametrize(("similar_graph", "expected_ops"), [(False, []), (True, ["regeneration"])])
async def test_overdue_daily_is_only_regenerated_when_the_similar_graph_is_readable(
    monkeypatch: pytest.MonkeyPatch, similar_graph: bool, expected_ops: list[str]
) -> None:
    runner, state, publisher, _ = build(
        monkeypatch, keys=keys_of("a", 12), in_catalog=12, similar_graph=similar_graph
    )
    state.state = GenerationState(DEMAND_REGENERATION, 0, False)
    snapshot_store = runner._snapshot_store
    snapshot_store.snapshot = replace(
        snapshot_store.snapshot,
        progress={REF: MixProgress(published=True, filled=0, due_at=NOW - timedelta(days=1), full=True)},
    )
    recommendations = CountingRecommendations()
    runner._recommendation_store = recommendations

    await runner.run_once()

    assert [call[0] for call in publisher.calls if call[0] in ("initial", "regeneration", "append")] == expected_ops
    assert recommendations.quick_picks_saves == len(expected_ops)
    # Suprimida la regeneración la demanda igualmente termina y lo vencido se aplaza: no hay bucle.
    assert state.recorded[0][2]["demand_after"] == DEMAND_NONE
    assert ("defer_overdue", generation_turn.MIX_RETRY_AFTER) in publisher.calls


def spacing_then_resolved(waits: list[float], spacing_times: int):
    """Un resolvedor que pide esperar `spacing_times` veces seguidas antes de cada resolución."""
    pending = {"left": spacing_times}

    async def resolve(candidate, *, jitter_fraction):
        if pending["left"] > 0:
            pending["left"] -= 1
            return CandidateOutcome(Kind.SPACING, wait_seconds=waits[0])
        pending["left"] = spacing_times
        return CandidateOutcome(Kind.RESOLVED, uuid.uuid4())

    return resolve


async def test_spacing_waits_inside_the_turn_and_resolves_every_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dos resoluciones seguidas con espaciado esperan y resuelven las dos; no es `budget_exhausted`."""
    runner, state, _, seen = build(
        monkeypatch, keys=keys_of("a", 16), in_catalog=4, resolve=spacing_then_resolved([2.5], spacing_times=1)
    )
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    runner._sleep = fake_sleep

    await runner.run_once()

    resolved_calls = [candidate for candidate in seen]
    assert len(resolved_calls) == 20  # 10 candidatos, cada uno pedido dos veces
    assert slept == [2.5] * 10
    assert state.recorded[0][1] == "published"


async def test_spacing_wait_is_capped_at_the_minimum_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, _, _, _ = build(
        monkeypatch, keys=keys_of("a", 16), resolve=spacing_then_resolved([999.0], spacing_times=1)
    )
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    runner._sleep = fake_sleep

    await runner.run_once()

    assert slept and set(slept) == {float(generation_turn.YTM_BACKGROUND_MIN_INTERVAL_SECONDS)}


async def test_spacing_that_never_clears_ends_as_budget_exhausted(monkeypatch: pytest.MonkeyPatch) -> None:
    async def always_spacing(candidate, *, jitter_fraction):
        return CandidateOutcome(Kind.SPACING, wait_seconds=1.0)

    runner, state, _, seen = build(monkeypatch, keys=keys_of("a", 16), resolve=always_spacing)
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    runner._sleep = fake_sleep

    await runner.run_once()

    assert len(seen) == generation_turn.MAX_SPACING_WAITS + 1
    assert len(slept) == generation_turn.MAX_SPACING_WAITS
    assert state.recorded[0][1] == "budget_exhausted"


async def test_no_budget_stops_without_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sin ficha o con disyuntor (`NO_BUDGET`) el turno para y no duerme."""
    async def no_budget(candidate, *, jitter_fraction):
        return CandidateOutcome(Kind.NO_BUDGET)

    runner, state, _, seen = build(monkeypatch, keys=keys_of("a", 16), resolve=no_budget)
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    runner._sleep = fake_sleep

    await runner.run_once()

    assert len(seen) == 1 and slept == []
    assert state.recorded[0][1] == "budget_exhausted"


async def test_exhausted_regeneration_defers_overdue_mixes_by_the_retry_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin aplazar `next_due_at`, `promote_due_regenerations` la vuelve a promover al instante."""
    runner, state, publisher, _ = build(monkeypatch, keys=keys_of("a", 12), in_catalog=12)
    state.state = GenerationState(DEMAND_REGENERATION, 0, False)

    await runner.run_once()

    assert state.recorded[0][2]["demand_after"] == DEMAND_NONE
    assert ("defer_overdue", generation_turn.MIX_RETRY_AFTER) in publisher.calls


async def test_initial_demand_ending_does_not_defer_anything(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, _, publisher, _ = build(monkeypatch, keys=keys_of("a", 12), in_catalog=12)

    await runner.run_once()

    assert not [call for call in publisher.calls if call[0] == "defer_overdue"]


async def test_turn_stops_at_the_time_budget_and_records_what_it_has(monkeypatch: pytest.MonkeyPatch) -> None:
    """10 x 25 s de espera pasaria del arriendo de 5 min; el tope corta el turno."""
    runner, state, _, seen = build(
        monkeypatch, keys=keys_of("a", 16), resolve=spacing_then_resolved([999.0], spacing_times=1)
    )
    monkeypatch.setattr(generation_turn, "TURN_TIME_BUDGET", timedelta(seconds=20))
    now = {"value": NOW}
    runner._clock = lambda: now["value"]

    async def fake_sleep(seconds: float) -> None:
        now["value"] += timedelta(seconds=seconds)

    runner._sleep = fake_sleep

    await runner.run_once()

    elapsed = now["value"] - NOW
    step = timedelta(seconds=generation_turn.YTM_BACKGROUND_MIN_INTERVAL_SECONDS)
    assert generation_turn.TURN_TIME_BUDGET <= elapsed < generation_turn.TURN_TIME_BUDGET + step
    assert len(seen) < 20
    assert state.recorded[0][1] == "attempt_limit"


class _RoundsMemory:
    """Memoria falsa: lo marcado como rechazado en la ronda 1 y como sin duración en la ronda 2."""

    def __init__(self, rejected, no_duration) -> None:
        self.rejected, self.no_duration, self.reads = rejected, no_duration, 0

    async def decided(self, keys):
        from melora.personalization.candidate_memory_store import MemoryHit

        self.reads += 1
        return {key: MemoryHit("rejected", None) for key in keys if key in self.rejected}

    async def exact_catalog_matches(self, keys):
        return {}

    async def durations(self, keys, *, readable, preferred=None):
        from melora.personalization.candidate_memory import NoDuration

        self.duration_args = (readable, dict(preferred or {}))
        return {key: NoDuration() for key in keys if key in self.no_duration}


def _duration_snapshot(*, readable=("listenbrainz",), top_tracks=None, tag_tracks=None):
    """Sólo lo que `settle_plan` lee de la fotografía para las duraciones."""
    from types import SimpleNamespace

    return SimpleNamespace(
        readable={"track_duration": readable},
        fetchable={"track_duration": ("listenbrainz",)},
        top_tracks=top_tracks or {},
        tag_tracks=tag_tracks or {},
    )


async def test_settle_plan_reads_durations_from_readable_providers_preferring_the_one_that_listed_the_track(
    monkeypatch,
) -> None:
    from melora.personalization.deep_cuts import TopTrack

    key = ("a", "1")
    monkeypatch.setattr(generation_turn, "plan_for", lambda *a, excluded=frozenset(): (PlannedMix(REF, (key,)),))
    monkeypatch.setattr(generation_turn, "names_by_key", lambda snapshot: {key: ("A", "1")})
    snapshot = _duration_snapshot(
        readable=("listenbrainz",), top_tracks={"a": (TopTrack("One", "1", 1, provider="listenbrainz"),)}
    )
    memory = _RoundsMemory(set(), set())

    await generation_turn.settle_plan(None, snapshot, memory)

    assert memory.duration_args == (("listenbrainz",), {key: "listenbrainz"})


async def test_settle_plan_repeats_until_no_new_dead_keys(monkeypatch) -> None:
    pool = [("a", str(i)) for i in range(6)]
    names = {key: ("A", key[1]) for key in pool}
    seen: list[set] = []

    def fake_plan(profile, snapshot, *, excluded=frozenset()):
        seen.append(set(excluded))
        return (PlannedMix(REF, tuple(key for key in pool if key not in excluded)[:3]),)

    monkeypatch.setattr(generation_turn, "plan_for", fake_plan)
    monkeypatch.setattr(generation_turn, "names_by_key", lambda snapshot: names)
    # Ronda 1 planifica 0,1,2: la 0 está rechazada. Ronda 2 planifica 1,2,3: la 3 no tiene duración.
    memory = _RoundsMemory(rejected={pool[0]}, no_duration={pool[3]})

    settled = await generation_turn.settle_plan(None, _duration_snapshot(),memory)

    assert seen == [set(), {pool[0]}, {pool[0], pool[3]}]
    assert settled.keys == [pool[1], pool[2], pool[4]]
    assert settled.planned[0].candidates == (pool[1], pool[2], pool[4])
    assert set(settled.memory) <= set(settled.keys)


async def test_settle_plan_stops_after_max_rounds(monkeypatch) -> None:
    pool = [("a", str(i)) for i in range(10)]
    calls = []

    def fake_plan(profile, snapshot, *, excluded=frozenset()):
        calls.append(len(excluded))
        return (PlannedMix(REF, tuple(key for key in pool if key not in excluded)[:1]),)

    monkeypatch.setattr(generation_turn, "plan_for", fake_plan)
    monkeypatch.setattr(generation_turn, "names_by_key", lambda snapshot: {})
    # Sin nombres todo candidato está muerto: cada ronda descubre uno nuevo y nunca converge.
    await generation_turn.settle_plan(None, _duration_snapshot(),_RoundsMemory(set(), set()))

    assert len(calls) == generation_turn.MAX_PLAN_ROUNDS


async def test_settle_plan_keeps_resolved_and_catalog_keys(monkeypatch) -> None:
    key = ("a", "1")

    class Memory(_RoundsMemory):
        async def decided(self, keys):
            from melora.personalization.candidate_memory_store import MemoryHit

            return {key: MemoryHit("resolved", uuid.uuid4())}

    monkeypatch.setattr(generation_turn, "plan_for", lambda *a, excluded=frozenset(): (PlannedMix(REF, (key,)),))
    monkeypatch.setattr(generation_turn, "names_by_key", lambda snapshot: {})

    settled = await generation_turn.settle_plan(None, _duration_snapshot(),Memory(set(), set()))

    assert settled.keys == [key]


async def test_settle_plan_keeps_publishable_keys_without_duration(monkeypatch) -> None:
    # `assemble_mix_tracks` publica toda candidata con `track_id` sin mirar la duración: una pista del catálogo o ya
    # resuelta cuya duración en Last.fm es nula no está muerta.
    in_catalog, resolved = ("a", "1"), ("a", "2")

    class Memory(_RoundsMemory):
        async def decided(self, keys):
            from melora.personalization.candidate_memory_store import MemoryHit

            return {resolved: MemoryHit("resolved", uuid.uuid4())}

        async def exact_catalog_matches(self, keys):
            return {in_catalog: uuid.uuid4()}

    def fake_plan(profile, snapshot, *, excluded=frozenset()):
        return (PlannedMix(REF, tuple(key for key in (in_catalog, resolved) if key not in excluded)),)

    monkeypatch.setattr(generation_turn, "plan_for", fake_plan)
    monkeypatch.setattr(generation_turn, "names_by_key", lambda snapshot: {})

    settled = await generation_turn.settle_plan(None, _duration_snapshot(),Memory(set(), {in_catalog, resolved}))

    assert settled.keys == [in_catalog, resolved]


async def test_settle_plan_plans_once_when_there_are_no_dead_keys(monkeypatch) -> None:
    key = ("a", "1")
    calls = []

    def fake_plan(profile, snapshot, *, excluded=frozenset()):
        calls.append(set(excluded))
        return (PlannedMix(REF, (key,)),)

    monkeypatch.setattr(generation_turn, "plan_for", fake_plan)
    monkeypatch.setattr(generation_turn, "names_by_key", lambda snapshot: {key: ("A", "1")})

    await generation_turn.settle_plan(None, _duration_snapshot(),_RoundsMemory(set(), set()))

    assert calls == [set()]


class _DemandStore:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.pools: list[object] = []

    async def request_neighbours(self, pool):
        self.pools.append(pool)
        if self.error is not None:
            raise self.error
        return 0


async def test_pool_graph_demand_receives_the_snapshot_pool_and_a_failure_does_not_stop_the_turn() -> None:
    snapshot = GenerationSnapshot.__new__(GenerationSnapshot)
    object.__setattr__(snapshot, "discovery_pool", (("a", "A"), ("b", "B")))
    for store in (_DemandStore(), _DemandStore(RuntimeError("down"))):
        runner = GenerationTurnRunner(
            state_store=None, profile_store=None, snapshot_store=None, memory_store=None,
            publisher=None, resolve=None, jitter=lambda: 0.0, graph_demand_store=store,
        )

        await runner._request_pool_graph(snapshot)

        assert store.pools == [snapshot.discovery_pool]
