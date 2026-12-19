"""Orquestador de loved: una prueba por rama, con dobles."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.loved_case_store import OpenedCase
from melora.lastfm.loved_free_stages import FreeHit
from melora.lastfm.loved_item_store import LovedItem
from melora.lastfm.loved_outcome import LovedOutcomeKind
from melora.lastfm.loved_resolver import (
    LOVED_DURATION_WAIT,
    LOVED_DURATION_WAIT_LIMIT,
    LovedResolver,
)
from melora.matching.models import ResolutionState
from melora.matching.service import QueuedOutcome
from melora.personalization.candidate_memory import NoDuration, Seconds, Unqueried
from melora.personalization.duration_access import DurationProviders
from melora.personalization.ytm_budget_store import ReserveResult, ReserveStatus, ResolutionClass
from melora.platform.errors import DatabaseUnavailableError

NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
KEY = ("artist", "title")
GRANTED = ReserveResult(ReserveStatus.GRANTED)


def make_item(**changes) -> LovedItem:
    values = {
        "user_id": uuid.uuid4(),
        "artist_key": KEY[0],
        "title_key": KEY[1],
        "artist_name": "Artist",
        "title": "Title",
        "loved_at": NOW,
        "normalizer_version": NORMALIZER_VERSION,
        "resolution_class": ResolutionClass.LOVED_INCREMENTAL,
    }
    values.update(changes)
    return LovedItem(**values)


class Fakes:
    """Todos los dobles en un sitio, para poder afirmar sobre lo que se llamó."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.settled: list = []
        self.settle_result = True
        self.hit: FreeHit | None = None
        self.open_case: OpenedCase | None = None
        self.opened: OpenedCase | None = OpenedCase(uuid.uuid4(), "queued", True)
        self.duration = Unqueried()
        self.readable_providers: tuple[str, ...] = ("listenbrainz",)
        self.fetchable_providers: tuple[str, ...] = ("lastfm",)
        self.duration_readable: tuple[str, ...] | None = None
        self.duration_preferred: dict | None = None
        self.reservation = GRANTED
        self.queued: QueuedOutcome = QueuedOutcome(ResolutionState.NO_CANDIDATES)
        self.resolve_error: BaseException | None = None
        self.resolve_delay = 0.0
        self.resolve_kwargs: dict = {}
        self.open_duration: object = "unset"
        self.expired: list = []
        self.expired_own: list = []
        self.expire_result = True
        self.closed_pick: uuid.UUID | None = None
        self.pick_reads: list = []
        self.reserved_classes: list = []
        self.renewed_classes: list = []

    def build(self, timeout: float = 5.0) -> LovedResolver:
        fakes = self

        class ItemStore:
            async def settle(self, item, outcome, *, now, jitter):
                fakes.calls.append("settle")
                fakes.settled.append((item, outcome, now, jitter))
                return fakes.settle_result

        class FreeStages:
            async def find(self, item):
                fakes.calls.append("free")
                return fakes.hit

        class CaseStore:
            async def find_open_case(self, item):
                fakes.calls.append("find_open_case")
                return fakes.open_case

            async def expire_with_mapping(self, item, case_id, hit):
                fakes.expired.append((item, case_id, hit))
                return fakes.expire_result

            async def expire_own_case(self, item, case_id):
                fakes.expired_own.append((item, case_id))
                return fakes.expire_result

            async def closed_case_pick(self, item, case_id):
                fakes.pick_reads.append((item, case_id))
                return fakes.closed_pick

            async def open_case(self, item, *, duration_s=None):
                fakes.calls.append("open_case")
                fakes.open_duration = duration_s
                return fakes.opened

        class Memory:
            async def durations(self, keys, *, readable, preferred=None):
                fakes.calls.append("durations")
                fakes.duration_readable = readable
                fakes.duration_preferred = preferred
                return {key: fakes.duration for key in keys}

        class Budget:
            async def renew_loved_demand(self, klass):
                fakes.calls.append("renew")
                fakes.renewed_classes.append(klass)

            async def try_reserve(self, *, klass):
                fakes.calls.append("reserve")
                fakes.reserved_classes.append(klass)
                return fakes.reservation

            async def record_rate_limited(self, jitter):
                fakes.calls.append(f"rate_limited:{jitter}")

            async def record_success(self):
                fakes.calls.append("success")

        class Service:
            async def resolve_queued(self, resolution_id, **kwargs):
                fakes.calls.append("resolve_queued")
                fakes.resolve_kwargs = {"resolution_id": resolution_id, **kwargs}
                if fakes.resolve_delay:
                    await asyncio.sleep(fakes.resolve_delay)
                if fakes.resolve_error is not None:
                    raise fakes.resolve_error
                return fakes.queued

        async def duration_providers():
            return DurationProviders(readable=fakes.readable_providers, fetchable=fakes.fetchable_providers)

        self.artwork = object()
        return LovedResolver(
            duration_providers=duration_providers,
            item_store=ItemStore(),
            free_stages=FreeStages(),
            case_store=CaseStore(),
            memory_store=Memory(),
            budget_store=Budget(),
            resolution_service=Service(),
            artwork_store=self.artwork,
            resolve_timeout_seconds=timeout,
        )


async def run(fakes: Fakes, item: LovedItem | None = None, *, timeout: float = 5.0):
    item = item or make_item()
    result = await fakes.build(timeout).resolve(item, now=NOW, jitter=0.25)
    return item, result.outcome


@pytest.mark.parametrize("settle_result", [True, False])
async def test_result_settled_reflects_what_settle_returned(settle_result):
    fakes = Fakes()
    fakes.settle_result = settle_result
    result = await fakes.build().resolve(make_item(), now=NOW, jitter=0.25)
    assert result.settled is settle_result
    assert result.outcome == fakes.settled[0][1]


@pytest.mark.parametrize("via", ["r0", "r2"])
async def test_free_hit_resolves_without_reserving(via):
    fakes = Fakes()
    track_id = uuid.uuid4()
    fakes.hit = FreeHit(track_id, via)
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.RESOLVED
    assert outcome.track_id == track_id
    assert outcome.own_case is False
    assert "reserve" not in fakes.calls
    assert "durations" not in fakes.calls


async def test_mapping_hit_expires_the_open_case():
    fakes = Fakes()
    fakes.open_case = OpenedCase(uuid.uuid4(), "queued", False)
    fakes.hit = FreeHit(uuid.uuid4(), "mapping", uuid.uuid4())
    item, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.RESOLVED
    assert fakes.expired == [(item, fakes.open_case.case_id, fakes.hit)]
    assert fakes.expired_own == []
    assert "reserve" not in fakes.calls


@pytest.mark.parametrize("via", ["r0", "r2"])
async def test_r0_and_r2_hits_expire_the_own_open_case(via):
    fakes = Fakes()
    fakes.open_case = OpenedCase(uuid.uuid4(), "queued", False)
    fakes.hit = FreeHit(uuid.uuid4(), via)
    item, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.RESOLVED
    assert fakes.expired_own == [(item, fakes.open_case.case_id)]
    assert fakes.expired == []


async def test_r35_mapping_hit_loses_the_race_to_a_manual_pick_and_keeps_the_pick():
    fakes = Fakes()
    chosen, mapped = uuid.uuid4(), uuid.uuid4()
    fakes.open_case = OpenedCase(uuid.uuid4(), ResolutionState.NEEDS_CHOICE.value, False)
    fakes.hit = FreeHit(mapped, "mapping", uuid.uuid4())
    fakes.expire_result = False
    fakes.closed_pick = chosen
    item, outcome = await run(fakes)
    assert fakes.pick_reads == [(item, fakes.open_case.case_id)]
    assert outcome.kind is LovedOutcomeKind.RESOLVED
    assert outcome.track_id == chosen
    assert outcome.resolution_id == fakes.open_case.case_id
    assert outcome.own_case is True


async def test_r35_own_case_close_false_without_pick_keeps_the_hit():
    fakes = Fakes()
    mapped = uuid.uuid4()
    fakes.open_case = OpenedCase(uuid.uuid4(), "queued", False)
    fakes.hit = FreeHit(mapped, "r0")
    fakes.expire_result = False
    fakes.closed_pick = None
    item, outcome = await run(fakes)
    assert fakes.pick_reads == [(item, fakes.open_case.case_id)]
    assert outcome.kind is LovedOutcomeKind.RESOLVED
    assert outcome.track_id == mapped
    assert outcome.resolution_id is None
    assert outcome.own_case is False


async def test_successful_close_does_not_read_the_pick():
    fakes = Fakes()
    fakes.open_case = OpenedCase(uuid.uuid4(), "queued", False)
    fakes.hit = FreeHit(uuid.uuid4(), "r0")
    await run(fakes)
    assert fakes.pick_reads == []


@pytest.mark.parametrize("via", ["r0", "r2", "mapping"])
async def test_free_hit_without_open_case_expires_nothing(via):
    fakes = Fakes()
    fakes.hit = FreeHit(uuid.uuid4(), via, uuid.uuid4() if via == "mapping" else None)
    await run(fakes)
    assert fakes.expired == [] and fakes.expired_own == []


async def test_own_needs_choice_case_gives_needs_pick_without_reserving():
    fakes = Fakes()
    fakes.open_case = OpenedCase(uuid.uuid4(), ResolutionState.NEEDS_CHOICE.value, False)
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.NEEDS_PICK
    assert outcome.resolution_id == fakes.open_case.case_id
    assert "reserve" not in fakes.calls


async def test_recent_unqueried_waits_for_duration_without_reserving():
    fakes = Fakes()
    item = make_item(awaiting_duration_since=NOW - timedelta(hours=1))
    _, outcome = await run(fakes, item)
    assert outcome.kind is LovedOutcomeKind.WAIT
    assert outcome.awaiting_duration is True
    assert outcome.until == NOW + LOVED_DURATION_WAIT
    assert "reserve" not in fakes.calls


async def test_first_unqueried_waits_too():
    fakes = Fakes()
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.WAIT
    assert outcome.awaiting_duration is True


async def test_unqueried_past_the_limit_reserves_without_duration():
    fakes = Fakes()
    item = make_item(awaiting_duration_since=NOW - LOVED_DURATION_WAIT_LIMIT)
    await run(fakes, item)
    assert "reserve" in fakes.calls
    assert fakes.open_duration is None


async def test_old_normalizer_version_reserves_without_duration():
    fakes = Fakes()
    fakes.duration = Seconds(200)
    await run(fakes, make_item(normalizer_version=NORMALIZER_VERSION - 1))
    assert fakes.open_duration is None
    assert "durations" not in fakes.calls


async def test_seconds_are_passed_to_open_case():
    fakes = Fakes()
    fakes.duration = Seconds(215)
    await run(fakes)
    assert fakes.open_duration == 215


async def test_duration_is_read_only_from_the_readable_providers_preferring_lastfm():
    fakes = Fakes()
    fakes.duration = Seconds(215)
    fakes.readable_providers = ("listenbrainz",)
    item = make_item()
    await run(fakes, item)
    assert fakes.duration_readable == ("listenbrainz",)
    assert fakes.duration_preferred == {(item.artist_key, item.title_key): "lastfm"}


async def test_unqueried_waits_when_some_provider_can_be_asked_for_durations():
    fakes = Fakes()
    fakes.duration = Unqueried()
    fakes.fetchable_providers = ("lastfm",)
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.WAIT
    assert outcome.awaiting_duration is True
    assert "reserve" not in fakes.calls


async def test_unqueried_does_not_wait_when_only_listenbrainz_can_be_asked_for_durations():
    # ListenBrainz no atiende la demanda de duraciones de los loved: esperar a que la aprenda de paso
    # dejaría la pista parada hasta el plazo.
    fakes = Fakes()
    fakes.duration = Unqueried()
    fakes.fetchable_providers = ("listenbrainz",)
    await run(fakes)
    assert "reserve" in fakes.calls


async def test_unqueried_does_not_wait_when_no_provider_can_be_asked_for_durations():
    fakes = Fakes()
    fakes.duration = Unqueried()
    fakes.fetchable_providers = ()
    await run(fakes)
    assert "reserve" in fakes.calls
    assert fakes.open_duration is None


async def test_no_duration_reserves_with_none():
    fakes = Fakes()
    fakes.duration = NoDuration()
    await run(fakes)
    assert "reserve" in fakes.calls
    assert fakes.open_duration is None


async def test_spacing_gives_spacing_with_wait_seconds():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.reservation = ReserveResult(ReserveStatus.SPACING, 7.5)
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.SPACING
    assert outcome.wait_seconds == 7.5
    assert "open_case" not in fakes.calls


async def test_denied_gives_no_budget():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.reservation = ReserveResult(ReserveStatus.DENIED)
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.NO_BUDGET
    assert "open_case" not in fakes.calls


async def test_reserve_uses_the_class_of_the_item():
    fakes = Fakes()
    fakes.duration = NoDuration()
    await run(fakes, make_item(resolution_class=ResolutionClass.LOVED_BULK))
    assert fakes.reserved_classes == [ResolutionClass.LOVED_BULK]


async def test_demand_is_renewed_once_right_before_reserving_with_the_item_class():
    fakes = Fakes()
    fakes.duration = NoDuration()
    await run(fakes, make_item(resolution_class=ResolutionClass.LOVED_BULK))
    assert fakes.renewed_classes == [ResolutionClass.LOVED_BULK]
    assert fakes.calls.count("renew") == 1
    assert fakes.calls.index("renew") + 1 == fakes.calls.index("reserve")


async def test_free_hit_does_not_renew_demand():
    fakes = Fakes()
    fakes.hit = FreeHit(uuid.uuid4(), "r0")
    await run(fakes)
    assert "renew" not in fakes.calls


async def test_duration_wait_does_not_renew_demand():
    fakes = Fakes()
    _, outcome = await run(fakes)
    assert outcome.awaiting_duration is True
    assert "renew" not in fakes.calls


async def test_needs_pick_from_open_case_does_not_renew_demand():
    fakes = Fakes()
    fakes.open_case = OpenedCase(uuid.uuid4(), ResolutionState.NEEDS_CHOICE.value, False)
    await run(fakes)
    assert "renew" not in fakes.calls


async def test_open_case_none_gives_wait_without_date():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.opened = None
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.WAIT
    assert outcome.until is None
    assert outcome.awaiting_duration is False
    assert "resolve_queued" not in fakes.calls


async def test_queued_race_after_reserving_waits_sixty_seconds():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.queued = QueuedOutcome(ResolutionState.QUEUED)
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.WAIT
    assert outcome.until == NOW + timedelta(seconds=60)
    assert fakes.settled[0][1].until == NOW + timedelta(seconds=60)


async def test_exception_gives_transient_and_leaves_breaker_alone():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.resolve_error = RuntimeError("secreto del proveedor")
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.TRANSIENT
    assert "success" not in fakes.calls


@pytest.mark.parametrize("error", [OSError("red caída"), TimeoutError("agotado")])
async def test_os_and_timeout_errors_from_resolve_queued_give_transient(error):
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.resolve_error = error
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.TRANSIENT


async def test_timeout_gives_transient():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.resolve_delay = 1.0
    _, outcome = await run(fakes, timeout=0.01)
    assert outcome.kind is LovedOutcomeKind.TRANSIENT


async def test_database_unavailable_propagates_and_does_not_settle():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.resolve_error = DatabaseUnavailableError("caída")
    with pytest.raises(DatabaseUnavailableError):
        await run(fakes)
    assert fakes.settled == []


async def test_resolved_case_calls_record_success():
    fakes = Fakes()
    fakes.duration = NoDuration()
    track_id = uuid.uuid4()
    fakes.queued = QueuedOutcome(ResolutionState.RESOLVED_AUTO, track_id=track_id)
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.RESOLVED
    assert outcome.own_case is True
    assert outcome.resolution_id == fakes.opened.case_id
    assert "success" in fakes.calls
    assert not any(call.startswith("rate_limited") for call in fakes.calls)


async def test_reused_case_does_not_touch_the_breaker():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.queued = QueuedOutcome(ResolutionState.RESOLVED_AUTO, reused=True, track_id=uuid.uuid4())
    await run(fakes)
    assert "success" not in fakes.calls
    assert not any(call.startswith("rate_limited") for call in fakes.calls)


async def test_rate_limited_case_records_it_with_jitter():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.queued = QueuedOutcome(ResolutionState.TRANSIENT_FAILURE, rate_limited=True)
    _, outcome = await run(fakes)
    assert outcome.kind is LovedOutcomeKind.RATE_LIMITED
    assert "rate_limited:0.25" in fakes.calls
    assert "success" not in fakes.calls


@pytest.mark.parametrize(
    "state", [ResolutionState.TRANSIENT_FAILURE, ResolutionState.QUEUED]
)
async def test_breaker_untouched_for_transient_and_queued(state):
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.queued = QueuedOutcome(state)
    await run(fakes)
    assert "success" not in fakes.calls
    assert not any(call.startswith("rate_limited") for call in fakes.calls)


async def test_resolve_queued_receives_system_actor_and_arguments():
    fakes = Fakes()
    fakes.duration = NoDuration()
    await run(fakes)
    assert fakes.resolve_kwargs["system_actor"] is True
    assert fakes.resolve_kwargs["cap"] == 0
    assert fakes.resolve_kwargs["artwork_store"] is fakes.artwork
    assert fakes.resolve_kwargs["resolution_id"] == fakes.opened.case_id


async def test_settle_receives_the_returned_outcome_once():
    fakes = Fakes()
    fakes.duration = NoDuration()
    item, outcome = await run(fakes)
    assert fakes.settled == [(item, outcome, NOW, 0.25)]
    assert fakes.calls[-1] == "settle"


async def test_spacing_is_also_settled():
    fakes = Fakes()
    fakes.duration = NoDuration()
    fakes.reservation = ReserveResult(ReserveStatus.SPACING, 3.0)
    item, outcome = await run(fakes)
    assert fakes.settled == [(item, outcome, NOW, 0.25)]
