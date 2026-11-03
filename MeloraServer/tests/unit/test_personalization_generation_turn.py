"""Ejecutor de un turno de generación, con dobles en memoria (M23b S12e)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from melora.personalization import generation_turn
from melora.personalization.batch_plan import DAILY, PlannedMix
from melora.personalization.candidate_memory import Seconds
from melora.personalization.profile import Profile
from melora.personalization.candidate_resolver import CandidateOutcome
from melora.personalization.candidate_resolver import CandidateOutcomeKind as Kind
from melora.personalization.deep_cuts import TopTrack
from melora.personalization.generation_snapshot_store import GenerationSnapshot
from melora.personalization.generation_state_store import (
    DEMAND_INITIAL,
    DEMAND_NONE,
    MIX_TURN_INTERVAL,
    ClaimedTurn,
    GenerationState,
)
from melora.personalization.generation_turn import GenerationTurnRunner
from melora.personalization.mix_publisher_store import PublishResult
from melora.personalization.turn_logic import OUTCOME_AWAITING_DURATION, OUTCOME_PROVIDER_DOWN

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

    async def record_turn(self, user_id, outcome, **kwargs):
        self.recorded.append((user_id, outcome, kwargs))


class FakeProfile:
    async def read_use_listening_history(self, user_id):
        return True

    async def load_profile(self, user_id):
        return Profile(seeds=(), known_tracks=frozenset(), track_familiarity={})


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

    async def durations(self, keys):
        return {key: self._durations[key] for key in keys if key in self._durations}


class FakePublisher:
    def __init__(self, result: PublishResult | None = None) -> None:
        self.calls = []
        self.result = result

    def _result(self, track_ids):
        return self.result or PublishResult(True, uuid.uuid4(), len(track_ids))

    async def publish_initial(self, guard, ref, track_ids, *, jitter_fraction):
        self.calls.append(("initial", ref, tuple(track_ids)))
        return self._result(track_ids)

    async def publish_regeneration(self, guard, ref, track_ids, *, jitter_fraction):
        self.calls.append(("regeneration", ref, tuple(track_ids)))
        return self._result(track_ids)

    async def append(self, guard, ref, track_ids):
        self.calls.append(("append", ref, tuple(track_ids)))
        return self._result(track_ids)

    async def remove_surplus_daily(self, guard, keep_slots):
        self.calls.append(("remove_surplus_daily", tuple(keep_slots)))
        return ()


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
) -> tuple[GenerationTurnRunner, FakeState, FakePublisher, list]:
    planned = (PlannedMix(REF, tuple(keys)),)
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
    )
    catalog = {key: uuid.uuid4() for key in keys[:in_catalog]}
    duration_map = {key: Seconds(200) for key in keys} if durations else {}
    state = FakeState(
        ClaimedTurn(USER, "user-key") if claimed else None, GenerationState(DEMAND_INITIAL, 0, False)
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

    assert len(seen) == 10  # DM-42: tope de resoluciones por turno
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


async def test_known_track_named_only_by_user_signals_is_resolved(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = keys_of("a", 3) + [("known", "song")]
    runner, _, _, seen = build(
        monkeypatch, keys=keys, signal_names={("known", "song"): ("Known Artist", "Known Song")}
    )

    await runner.run_once()

    assert ("Known Artist", "Known Song") in {(c.artist_name, c.title) for c in seen}


async def test_changed_guard_does_not_record_published_nor_keep_publishing(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, state, publisher, _ = build(
        monkeypatch, keys=keys_of("a", 12), in_catalog=12, publish_result=PublishResult(False)
    )

    await runner.run_once()

    (_, outcome, kwargs), = state.recorded
    assert outcome != "published" and kwargs["counts_toward_cycle"] is False
    assert kwargs["demand_after"] == DEMAND_INITIAL
    assert [call[0] for call in publisher.calls] == ["initial"]  # ni `remove_surplus_daily`
