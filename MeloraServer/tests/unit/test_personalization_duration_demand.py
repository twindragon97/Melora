"""`wanted_durations_for` con dobles en memoria (M23b S3c-1)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from melora.personalization import duration_demand
from melora.personalization.batch_plan import DAILY, PlannedMix
from melora.personalization.candidate_memory import Seconds, Unqueried
from melora.personalization.duration_demand import DurationRequest, wanted_durations_for
from melora.personalization.generation_state_store import DEMAND_INITIAL, DEMAND_NONE, GenerationState
from melora.personalization.turn_queue import DURATION_PREFETCH, MixProgress, candidate_queue

USER = uuid.uuid4()
REF = (DAILY, 1)


class FakeState:
    def __init__(self, demand: str) -> None:
        self.demand = demand

    async def read_state(self, user_id):
        return GenerationState(self.demand, 0, False)


def install(monkeypatch: pytest.MonkeyPatch, *, count: int, durations: dict, unnamed: set | None = None):
    calls = []
    keys = [("a", f"t{n}") for n in range(count)]
    names = {key: ("Artist A", key[1].upper()) for key in keys if key not in (unnamed or set())}

    async def fake_prepare(user_id, **kwargs):
        calls.append(user_id)
        return SimpleNamespace(
            queue=tuple((REF, key) for key in keys),
            durations={key: durations.get(key, Unqueried()) for key in keys},
            names=names,
        )

    monkeypatch.setattr(duration_demand, "prepare_turn", fake_prepare)
    return keys, calls


async def ask(demand: str):
    return await wanted_durations_for(
        USER, state_store=FakeState(demand), profile_store=None, snapshot_store=None, memory_store=None
    )


async def test_without_demand_returns_nothing_and_reads_nothing(monkeypatch) -> None:
    _, calls = install(monkeypatch, count=5, durations={})
    assert await ask(DEMAND_NONE) == ()
    assert calls == []


async def test_with_demand_first_twenty_without_duration(monkeypatch) -> None:
    keys, _ = install(monkeypatch, count=30, durations={("a", "t0"): Seconds(200)})
    result = await ask(DEMAND_INITIAL)
    assert [request.key for request in result] == keys[1 : 1 + DURATION_PREFETCH]
    assert result[0] == DurationRequest(("a", "t1"), "Artist A", "T1")


async def test_unnamed_candidate_is_not_requested(monkeypatch) -> None:
    keys, _ = install(monkeypatch, count=3, durations={}, unnamed={("a", "t1")})
    result = await ask(DEMAND_INITIAL)
    assert [request.key for request in result] == [keys[0], keys[2]]


async def test_prefetch_skips_keys_of_settled_mix(monkeypatch) -> None:
    """Un mix publicado, lleno y con plazo futuro (demanda `initial`) no aporta claves a la precarga."""
    now = datetime(2026, 11, 3, tzinfo=UTC)
    settled_ref, open_ref = (DAILY, 1), (DAILY, 2)
    settled_key, open_key = ("a", "settled"), ("a", "open")
    planned = [PlannedMix(settled_ref, (settled_key,)), PlannedMix(open_ref, (open_key,))]
    progress = {
        settled_ref: MixProgress(published=True, filled=0, due_at=now + timedelta(days=1), full=True),
        open_ref: MixProgress(published=True, filled=0, due_at=now + timedelta(days=2)),
    }

    async def real_queue_prepare(user_id, *, demand=None, now=None, **kwargs):
        queue = candidate_queue(planned, progress, set(), demand=demand, now=now)
        return SimpleNamespace(
            queue=queue,
            durations={settled_key: Unqueried(), open_key: Unqueried()},
            names={settled_key: ("A", "S"), open_key: ("A", "O")},
        )

    monkeypatch.setattr(duration_demand, "prepare_turn", real_queue_prepare)
    result = await wanted_durations_for(
        USER, state_store=FakeState(DEMAND_INITIAL), profile_store=None, snapshot_store=None, memory_store=None,
        clock=lambda: now,
    )
    assert [request.key for request in result] == [open_key]


async def test_pool_without_demand_returns_nothing_and_loads_nothing() -> None:
    class Boom:
        async def read_use_listening_history(self, user_id):
            raise AssertionError("no debía leerse")

    result = await duration_demand.discovery_pool_for(
        USER, state_store=FakeState(DEMAND_NONE), profile_store=Boom(), snapshot_store=None
    )
    assert result == ()


async def test_pool_with_demand_returns_snapshot_pool() -> None:
    class Profiles:
        async def read_use_listening_history(self, user_id):
            return True

        async def load_profile(self, user_id):
            return "profile"

    class Snapshots:
        async def load(self, user_id, profile, *, use_listening_history):
            return SimpleNamespace(discovery_pool=(("p1", "P1"),))

    result = await duration_demand.discovery_pool_for(
        USER, state_store=FakeState(DEMAND_INITIAL), profile_store=Profiles(), snapshot_store=Snapshots()
    )
    assert result == (("p1", "P1"),)
