"""`BulkDrainer.run_turn` (M14 S5a), sin base real.

Orquestación: `bulk_store`, `store`, `matching_store`, `admit_track` y la clave 9
se sustituyen por dobles que anotan las llamadas. Que el SQL haga lo que dice se
prueba en integración (S5-IT).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from melora.acquisition import bulk_drainer as module
from melora.acquisition.bulk_drainer import BulkDrainer, BulkDrainSettings
from melora.acquisition.bulk_store import (
    BulkItemSnapshot,
    DrainCandidate,
    NeedsPickCandidate,
    NewBulkItem,
    SettleCandidate,
)
from melora.acquisition.models import (
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    JobState,
)
from melora.identity.permission_store import EffectivePermissions, UnknownUserError
from melora.identity.permissions import Permission
from melora.audit.search_result_audit import SearchResultDailyCapReachedError
from melora.catalog.materialization import NotOfficialVideoError, plan_materialization
from melora.catalog.search_result_materialization import _plan_with_artist_credit
from melora.providers.catalog import SongDetails
from melora.matching.models import ResolutionState
from melora.platform.errors import DatabaseUnavailableError
from melora.matching.service import RequestedResolution
from melora.providers.errors import RateLimited, UpstreamUnavailable

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)


class _Begin:
    def __init__(self, value: Any) -> None:
        self._value = value

    async def __aenter__(self) -> Any:
        return self._value

    async def __aexit__(self, *args: object) -> bool:
        return False


class _Connection:
    def begin(self) -> _Begin:
        return _Begin(self)

    async def scalar(self, statement: object, params: object = None) -> datetime:
        return NOW  # el `SELECT now()` de la base


class _Engine:
    def __init__(self) -> None:
        self.connection = _Connection()

    def connect(self) -> _Begin:
        return _Begin(self.connection)

    def begin(self) -> _Begin:
        return _Begin(self.connection)


def _item(
    *,
    state: BulkItemState = BulkItemState.DEFERRED,
    reason: BulkDeferredReason | None = BulkDeferredReason.QUOTA,
    position: int = 0,
) -> BulkItemSnapshot:
    return BulkItemSnapshot(
        id=uuid.uuid4(),
        bulk_id=uuid.uuid4(),
        position=position,
        track_id=uuid.uuid4(),
        variant_key="v",
        external_video_id=None,
        display_snapshot={},
        job_id=None,
        resolution_id=uuid.uuid4() if state is BulkItemState.NEEDS_PICK else None,
        state=state,
        deferred_reason=reason if state is BulkItemState.DEFERRED else None,
        failure_class=None,
        attempts=0,
        next_attempt_at=None,
        created_at=NOW,
        resolved_at=None,
    )


def _candidate(
    user_id: uuid.UUID,
    *,
    item: BulkItemSnapshot | None = None,
    bulk_age_minutes: int = 0,
    position: int = 0,
) -> DrainCandidate:
    return DrainCandidate(
        item=item or _item(position=position),
        user_id=user_id,
        bulk_created_at=NOW - timedelta(minutes=bulk_age_minutes),
        created_session_id=None,
    )


class _World:
    """Estado que los dobles leen y las llamadas que anotan."""

    def __init__(self) -> None:
        self.lock_acquired = True
        self.settleable: list[SettleCandidate] = []
        self.needs_pick: list[NeedsPickCandidate] = []
        self.due: list[DrainCandidate] = []
        self.idle_bulks: list[uuid.UUID] = []
        self.identity_confirmed: set[uuid.UUID] = set()
        self.users: dict[uuid.UUID, tuple[str, str]] = {}
        self.permissions: dict[uuid.UUID, frozenset[Permission]] = {}
        self.admission: dict[uuid.UUID, NewBulkItem | None] = {}
        self.transitions: list[dict[str, Any]] = []
        self.admitted_item_positions: list[uuid.UUID] = []
        self.quota_locks: list[uuid.UUID] = []
        self.rank_recomputes: list[tuple[uuid.UUID, list[uuid.UUID]]] = []
        self.purge_cutoffs: list[datetime] = []
        self.finished: list[uuid.UUID] = []
        self.lock_attempts = 0
        self.lock_releases = 0
        self.due_query: dict[str, Any] = {}
        # S5b: proveedor, ritmo y tope diario.
        self.now = NOW
        self.sleeps: list[float] = []
        self.events: list[str] = []
        self.provider_due: list[DrainCandidate] = []
        self.postponed: list[dict[str, Any]] = []
        self.provider_call_times: list[datetime] = []
        # X1: peticiones reales (crédito del artista) que hace el planificador falso.
        self.prepare_requests = 0
        self.request_times: list[datetime] = []
        self.resolutions: dict[uuid.UUID, Any] = {}
        self.song_details: dict[str, Any] = {}
        self.rejections: dict[str, Exception] = {}
        self.mapped_videos: dict[str, uuid.UUID] = {}
        self.materialized_track = uuid.uuid4()
        self.materialize_error: Exception | None = None
        self.cap_used = 0
        self.cap_slot: datetime | None = NOW + timedelta(hours=5)
        self.assign_ok = True
        self.sibling_state: BulkItemState | None = BulkItemState.ACTIVE
        self.sibling_failure_class: BulkFailureClass | None = None
        self.assigned: list[dict[str, Any]] = []
        # F6b: reabrir el lote `finished` de un pick que se admite.
        self.can_reopen = True
        self.reopened: list[uuid.UUID] = []
        # F2: usuarios con `paused_at` puesto en el momento de la admisión.
        self.paused_users: set[uuid.UUID] = set()

    def register_user(self, *, status: str = "active", can_download: bool = True) -> uuid.UUID:
        user_id = uuid.uuid4()
        self.users[user_id] = ("listener", status)
        self.permissions[user_id] = (
            frozenset({Permission.DOWNLOADS_REQUEST}) if can_download else frozenset()
        )
        return user_id


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    world = _World()
    items_by_id: dict[uuid.UUID, BulkItemSnapshot] = {}

    @asynccontextmanager
    async def hold_lock(engine: Any) -> AsyncIterator[Any]:
        world.lock_attempts += 1
        try:
            yield engine.connection if world.lock_acquired else None
        finally:
            world.lock_releases += 1

    async def list_settleable_items(connection: Any, *, limit: int) -> list[SettleCandidate]:
        return world.settleable

    async def list_needs_pick_items(
        connection: Any, *, per_user_limit: int, limit: int
    ) -> list[NeedsPickCandidate]:
        return world.needs_pick

    async def list_due_deferred_items(
        connection: Any, *, now: datetime, per_user_limit: int
    ) -> list[DrainCandidate]:
        world.due_query = {"now": now, "per_user_limit": per_user_limit}
        return world.due

    async def list_due_provider_items(
        connection: Any, *, now: datetime, per_user_limit: int
    ) -> list[DrainCandidate]:
        return world.provider_due

    async def postpone_item(connection: Any, **kwargs: Any) -> bool:
        world.postponed.append(kwargs)
        return True

    async def assign_track(connection: Any, **kwargs: Any) -> bool:
        world.events.append("assign")
        world.assigned.append(kwargs)
        return world.assign_ok

    async def sibling_for_track(
        connection: Any, **kwargs: Any
    ) -> tuple[BulkItemState, BulkFailureClass | None] | None:
        if world.sibling_state is None:
            return None
        return world.sibling_state, world.sibling_failure_class

    async def track_variant_key(connection: Any, track_id: uuid.UUID) -> str | None:
        return "variant"

    async def find_visible(
        connection: Any, *, user_id: uuid.UUID, video_ids: list[str]
    ) -> dict[str, uuid.UUID]:
        return {v: world.mapped_videos[v] for v in video_ids if v in world.mapped_videos}

    async def count_downloads(connection: Any, user_id: uuid.UUID, now: datetime) -> int:
        return world.cap_used

    async def next_slot(connection: Any, user_id: uuid.UUID, now: datetime) -> datetime | None:
        return world.cap_slot

    def plan(details: Any) -> object:
        rejection = world.rejections.get(details.video_id)
        if rejection is not None:
            raise rejection
        return details

    async def prepare(
        engine: Any, provider: Any, details: Any, *, run_request: Any = None, artwork_store: Any = None
    ) -> object:
        world.provider_call_times.append(world.now)
        world.events.append("prepare")

        async def credit() -> None:
            world.request_times.append(world.now)

        for _ in range(world.prepare_requests):
            await run_request(credit)
        return details

    async def materialize(connection: Any, plan: Any, **kwargs: Any) -> object:
        world.events.append("materialize")
        if world.materialize_error is not None:
            raise world.materialize_error
        return SimpleNamespace(track_id=world.materialized_track)

    async def list_idle_active_bulk_ids(connection: Any) -> list[uuid.UUID]:
        return world.idle_bulks

    async def mark_bulk_finished(connection: Any, *, bulk_id: uuid.UUID) -> bool:
        world.finished.append(bulk_id)
        return True

    async def reopen_finished_bulk(connection: Any, *, bulk_id: uuid.UUID) -> bool:
        world.reopened.append(bulk_id)
        return world.can_reopen

    async def purge_closed_bulks(connection: Any, *, cutoff: datetime) -> int:
        world.purge_cutoffs.append(cutoff)
        return 3

    async def read_user_standing(
        connection: Any, *, user_id: uuid.UUID
    ) -> tuple[str, str] | None:
        return world.users.get(user_id)

    async def transition_item(connection: Any, **kwargs: Any) -> bool:
        world.transitions.append(kwargs)
        return True

    async def lock_item(connection: Any, *, item_id: uuid.UUID) -> BulkItemSnapshot | None:
        return items_by_id.get(item_id)

    async def lock_quota(connection: Any, *, user_id: uuid.UUID) -> None:
        world.quota_locks.append(user_id)

    async def recompute_effective_rank(
        connection: Any, *, user_id: uuid.UUID, job_ids: list[uuid.UUID]
    ) -> None:
        world.rank_recomputes.append((user_id, list(job_ids)))

    async def confirmed_identity_of(connection: Any, track_id: uuid.UUID) -> tuple[str, str] | None:
        return ("video", "high") if track_id in world.identity_confirmed else None

    async def admit_track(
        acquisition: Any,
        connection: Any,
        *,
        user_id: uuid.UUID,
        position: int,
        track_id: uuid.UUID,
        variant_key: str,
    ) -> NewBulkItem | None:
        world.admitted_item_positions.append(track_id)
        world.events.append("admit")
        return world.admission[track_id]

    world.items_by_id = items_by_id  # type: ignore[attr-defined]
    monkeypatch.setattr(module, "try_hold_bulk_drainer_lock", hold_lock)
    monkeypatch.setattr(module, "admit_track", admit_track)
    monkeypatch.setattr(module, "find_visible_catalog_tracks", find_visible)
    monkeypatch.setattr(module, "count_search_result_downloads", count_downloads)
    monkeypatch.setattr(module, "next_search_result_slot_at", next_slot)
    monkeypatch.setattr(module, "plan_materialization", plan)
    monkeypatch.setattr(module, "prepare_materialization_plan", prepare)
    monkeypatch.setattr(module, "materialize_planned_on", materialize)
    monkeypatch.setattr(
        module,
        "bulk_store",
        SimpleNamespace(
            list_settleable_items=list_settleable_items,
            list_needs_pick_items=list_needs_pick_items,
            list_due_deferred_items=list_due_deferred_items,
            list_due_provider_items=list_due_provider_items,
            postpone_item=postpone_item,
            assign_track=assign_track,
            sibling_for_track=sibling_for_track,
            list_idle_active_bulk_ids=list_idle_active_bulk_ids,
            mark_bulk_finished=mark_bulk_finished,
            reopen_finished_bulk=reopen_finished_bulk,
            purge_closed_bulks=purge_closed_bulks,
            read_user_standing=read_user_standing,
            transition_item=transition_item,
            lock_item=lock_item,
        ),
    )
    monkeypatch.setattr(
        module,
        "store",
        SimpleNamespace(
            lock_active_request_quota=lock_quota,
            track_variant_key=track_variant_key,
            recompute_effective_rank=recompute_effective_rank,
        ),
    )
    monkeypatch.setattr(
        module, "matching_store", SimpleNamespace(confirmed_identity_of=confirmed_identity_of)
    )

    async def read_is_paused(connection: Any, *, user_id: uuid.UUID) -> bool | None:
        return True if user_id in world.paused_users else None

    monkeypatch.setattr(module, "own_pause", SimpleNamespace(read_is_paused=read_is_paused))
    return world


class _Resolution:
    def __init__(self, world: _World) -> None:
        self._world = world

    async def request(
        self, *, track_id: uuid.UUID, user_id: uuid.UUID, session_id: uuid.UUID | None
    ) -> RequestedResolution:
        self._world.provider_call_times.append(self._world.now)
        self._world.events.append("identify")
        outcome = self._world.resolutions[track_id]
        if isinstance(outcome, RateLimited):
            # Como `ResolutionService.request`: el resolvedor convierte el 429 en
            # `TRANSIENT_FAILURE` y el servicio lo señala, no lo lanza.
            return RequestedResolution(
                resolution_id=None,
                state=ResolutionState.TRANSIENT_FAILURE,
                already_open=False,
                rate_limited=True,
            )
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _Provider:
    def __init__(self, world: _World) -> None:
        self._world = world

    async def get_song_details(self, video_id: str) -> Any:
        self._world.provider_call_times.append(self._world.now)
        self._world.events.append("details")
        outcome = self._world.song_details[video_id]
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome):
            return await outcome()
        return outcome


def _drainer(
    world: _World,
    *,
    batch: int = 10,
    purge_after_days: int = 30,
    cap: int = 100,
    call_timeout: float = 15,
) -> BulkDrainer:
    permission_store = AsyncMock()

    async def load(user_id: uuid.UUID, role: object) -> EffectivePermissions:
        if user_id not in world.permissions:
            raise UnknownUserError(str(user_id))
        return EffectivePermissions(permissions=world.permissions[user_id], version=1)

    permission_store.load = load

    async def sleep(seconds: float) -> None:
        world.sleeps.append(seconds)
        world.now += timedelta(seconds=seconds)

    return BulkDrainer(
        engine=_Engine(),  # type: ignore[arg-type]
        acquisition=AsyncMock(),
        permission_store=permission_store,
        settings=BulkDrainSettings(
            batch=batch,
            purge_after_days=purge_after_days,
            provider_min_interval_seconds=6,
            provider_call_timeout_seconds=call_timeout,
        ),
        clock=lambda: world.now,
        resolution=_Resolution(world),  # type: ignore[arg-type]
        catalog_provider=lambda: _Provider(world),  # type: ignore[arg-type,return-value]
        search_result_daily_cap=cap,
        sleep=sleep,
    )


def _track_with_admission(
    world: _World, candidate: DrainCandidate, outcome: NewBulkItem | None
) -> None:
    world.items_by_id[candidate.item.id] = candidate.item  # type: ignore[attr-defined]
    assert candidate.item.track_id is not None
    world.admission[candidate.item.track_id] = outcome


def _active_job(job_id: uuid.UUID) -> NewBulkItem:
    return NewBulkItem(
        position=0,
        track_id=None,
        variant_key=None,
        external_video_id=None,
        display_snapshot={},
        state=BulkItemState.ACTIVE,
        job_id=job_id,
    )


def _still_quota() -> NewBulkItem:
    return NewBulkItem(
        position=0,
        track_id=None,
        variant_key=None,
        external_video_id=None,
        display_snapshot={},
        state=BulkItemState.DEFERRED,
        deferred_reason=BulkDeferredReason.QUOTA,
    )


async def test_lock_skipped_does_nothing(world: _World) -> None:
    user = world.register_user()
    world.lock_acquired = False
    world.settleable = [SettleCandidate(uuid.uuid4(), JobState.AVAILABLE.value)]
    world.due = [_candidate(user)]
    world.idle_bulks = [uuid.uuid4()]

    result = await _drainer(world).run_turn()

    assert result.lock_skipped is True
    assert (world.transitions, world.finished, world.purge_cutoffs) == ([], [], [])
    assert world.quota_locks == []


async def test_session_lock_is_released_even_when_the_turn_raises(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def explode(connection: Any, *, limit: int) -> list[SettleCandidate]:
        raise RuntimeError("boom")

    monkeypatch.setattr(module.bulk_store, "list_settleable_items", explode)

    with pytest.raises(RuntimeError):
        await _drainer(world).run_turn()

    assert (world.lock_attempts, world.lock_releases) == (1, 1)


async def test_settle_maps_job_state_to_item_state(world: _World) -> None:
    done, broken = uuid.uuid4(), uuid.uuid4()
    world.settleable = [
        SettleCandidate(done, JobState.AVAILABLE.value),
        SettleCandidate(broken, JobState.FAILED.value),
    ]

    result = await _drainer(world).run_turn()

    by_item = {t["item_id"]: t for t in world.transitions}
    assert by_item[done]["to_state"] is BulkItemState.FULFILLED
    assert by_item[done]["failure_class"] is None
    assert by_item[broken]["to_state"] is BulkItemState.FAILED
    assert by_item[broken]["failure_class"] is BulkFailureClass.PREVIOUS_FAILURE
    assert all(t["from_state"] is BulkItemState.ACTIVE for t in world.transitions)
    assert (result.fulfilled, result.failed) == (1, 1)


async def test_idle_bulks_are_finished(world: _World) -> None:
    idle = uuid.uuid4()
    world.idle_bulks = [idle]

    result = await _drainer(world).run_turn()

    assert world.finished == [idle]
    assert result.bulks_finished == 1


async def test_purge_cutoff_is_clock_minus_retention(world: _World) -> None:
    result = await _drainer(world, purge_after_days=30).run_turn()

    assert world.purge_cutoffs == [NOW - timedelta(days=30)]
    assert result.bulks_purged == 3


async def test_needs_pick_confirmed_is_admitted(world: _World) -> None:
    user = world.register_user()
    candidate = _candidate(user, item=_item(state=BulkItemState.NEEDS_PICK))
    assert candidate.item.track_id is not None
    world.needs_pick = [NeedsPickCandidate(candidate, ResolutionState.RESOLVED_MANUAL.value)]
    world.identity_confirmed = {candidate.item.track_id}
    _track_with_admission(world, candidate, _active_job(uuid.uuid4()))

    result = await _drainer(world).run_turn()

    assert result.admitted == 1
    (transition,) = world.transitions
    assert transition["from_state"] is BulkItemState.NEEDS_PICK
    assert transition["to_state"] is BulkItemState.ACTIVE
    assert world.reopened == [candidate.item.bulk_id]


async def test_admitting_an_item_recomputes_the_rank_of_its_job_for_its_own_user(
    world: _World,
) -> None:
    user = world.register_user()
    candidate = _candidate(user, item=_item(state=BulkItemState.NEEDS_PICK))
    assert candidate.item.track_id is not None
    world.needs_pick = [NeedsPickCandidate(candidate, ResolutionState.RESOLVED_MANUAL.value)]
    world.identity_confirmed = {candidate.item.track_id}
    job_id = uuid.uuid4()
    _track_with_admission(world, candidate, _active_job(job_id))

    await _drainer(world).run_turn()

    assert world.rank_recomputes == [(user, [job_id])]


async def test_admitting_a_pick_of_a_finished_bulk_with_another_active_one_closes_the_pick(
    world: _World,
) -> None:
    user = world.register_user()
    candidate = _candidate(user, item=_item(state=BulkItemState.NEEDS_PICK))
    assert candidate.item.track_id is not None
    world.needs_pick = [NeedsPickCandidate(candidate, ResolutionState.RESOLVED_MANUAL.value)]
    world.identity_confirmed = {candidate.item.track_id}
    world.can_reopen = False  # el usuario ya tiene otro lote activo para esa lista
    _track_with_admission(world, candidate, _active_job(uuid.uuid4()))

    result = await _drainer(world).run_turn()

    assert world.admitted_item_positions == []
    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.FAILED
    assert transition["failure_class"] is BulkFailureClass.PICK_DISMISSED
    assert (result.admitted, result.failed) == (0, 1)


async def test_the_cursor_rotates_past_a_user_that_has_no_candidates_any_more(
    world: _World,
) -> None:
    first, second, third = (world.register_user() for _ in range(3))
    drainer = _drainer(world)

    def queues_of(*users: uuid.UUID) -> dict[uuid.UUID, list[DrainCandidate]]:
        return {user: [_candidate(user)] for user in users}

    drainer._rotated_after_last_served(queues_of(first, second, third))
    drainer._last_served_user_id = second
    # `second` se quedó sin nada: el siguiente es `third`, no la cabeza.
    rotated = drainer._rotated_after_last_served(queues_of(first, third))

    assert list(rotated) == [third, first]


def test_deferred_items_of_two_bulks_are_admitted_in_the_order_of_adr_0028_5_2() -> None:
    """Mismo usuario, dos lotes con posiciones solapadas: primero `position`, y a
    igual posicion el lote mas reciente (el mismo orden del `#n` de Downloads).
    """
    user = uuid.uuid4()
    older = _candidate(user, bulk_age_minutes=10, position=0)
    newer = _candidate(user, bulk_age_minutes=1, position=0)
    older_second = _candidate(user, bulk_age_minutes=10, position=1)
    newer_second = _candidate(user, bulk_age_minutes=1, position=1)

    ordered = module._in_admission_order([older_second, older, newer_second, newer])

    assert ordered == [newer, older, newer_second, older_second]


async def test_needs_pick_dismissed_fails_and_open_is_left(world: _World) -> None:
    user = world.register_user()
    dismissed = _candidate(user, item=_item(state=BulkItemState.NEEDS_PICK))
    still_open = _candidate(user, item=_item(state=BulkItemState.NEEDS_PICK))
    world.needs_pick = [
        NeedsPickCandidate(dismissed, ResolutionState.DISMISSED.value),
        NeedsPickCandidate(still_open, ResolutionState.NEEDS_CHOICE.value),
    ]

    result = await _drainer(world).run_turn()

    (transition,) = world.transitions
    assert transition["item_id"] == dismissed.item.id
    assert transition["to_state"] is BulkItemState.FAILED
    assert transition["failure_class"] is BulkFailureClass.PICK_DISMISSED
    assert world.admitted_item_positions == []
    assert result.failed == 1


async def test_quota_still_full_stays_deferred_without_writing(world: _World) -> None:
    user = world.register_user()
    candidate = _candidate(user)
    world.due = [candidate]
    _track_with_admission(world, candidate, _still_quota())

    result = await _drainer(world).run_turn()

    assert world.transitions == []
    assert world.quota_locks == [user]
    assert result.still_deferred == 1


async def test_quota_full_skips_the_rest_of_that_users_items(world: _World) -> None:
    user = world.register_user()
    first, second = _candidate(user, position=0), _candidate(user, position=1)
    world.due = [first, second]
    _track_with_admission(world, first, _still_quota())
    _track_with_admission(world, second, _active_job(uuid.uuid4()))

    await _drainer(world).run_turn()

    assert world.admitted_item_positions == [first.item.track_id]


async def test_deferred_item_with_room_becomes_active(world: _World) -> None:
    user = world.register_user()
    candidate = _candidate(user)
    job_id = uuid.uuid4()
    world.due = [candidate]
    _track_with_admission(world, candidate, _active_job(job_id))

    result = await _drainer(world).run_turn()

    (transition,) = world.transitions
    assert transition["from_state"] is BulkItemState.DEFERRED
    assert transition["to_state"] is BulkItemState.ACTIVE
    assert transition["job_id"] == job_id
    assert result.admitted == 1


async def test_deferred_item_of_a_user_paused_at_admission_time_is_left_untouched(
    world: _World,
) -> None:
    user = world.register_user()
    candidate = _candidate(user)
    world.due = [candidate]
    _track_with_admission(world, candidate, _active_job(uuid.uuid4()))
    world.paused_users.add(user)

    result = await _drainer(world).run_turn()

    assert world.transitions == []
    assert world.postponed == []
    assert world.admitted_item_positions == []
    assert result.admitted == 0
    assert result.errors == 0


async def test_materialization_of_a_user_paused_meanwhile_admits_and_assigns_nothing(
    world: _World,
) -> None:
    candidate = _materializable(world)
    world.paused_users.add(candidate.user_id)

    result = await _drainer(world).run_turn()

    assert "materialize" not in world.events
    assert "assign" not in world.events
    assert "admit" not in world.events
    assert world.transitions == []
    assert world.postponed == []
    assert result.admitted == 0
    assert result.errors == 0


async def test_only_the_paused_user_is_skipped_at_admission(world: _World) -> None:
    paused = world.register_user()
    active = world.register_user()
    paused_candidate = _candidate(paused)
    active_candidate = _candidate(active)
    world.due = [paused_candidate, active_candidate]
    _track_with_admission(world, paused_candidate, _active_job(uuid.uuid4()))
    _track_with_admission(world, active_candidate, _active_job(uuid.uuid4()))
    world.paused_users.add(paused)

    await _drainer(world).run_turn()

    assert world.admitted_item_positions == [active_candidate.item.track_id]


@pytest.mark.parametrize("scenario", ["no_permission", "disabled", "gone"])
async def test_permission_revoked_cancels_without_admitting(
    world: _World, scenario: str
) -> None:
    user = world.register_user(
        status="disabled" if scenario == "disabled" else "active",
        can_download=scenario != "no_permission",
    )
    if scenario == "gone":
        del world.users[user]
    candidate = _candidate(user)
    world.due = [candidate]
    _track_with_admission(world, candidate, _active_job(uuid.uuid4()))

    result = await _drainer(world).run_turn()

    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.CANCELLED
    assert transition["failure_class"] is BulkFailureClass.PERMISSION_REVOKED
    assert world.admitted_item_positions == []
    assert world.quota_locks == []
    assert result.cancelled_permission_revoked == 1


async def test_round_robin_gives_each_user_one_item_per_round(world: _World) -> None:
    alice, bob = world.register_user(), world.register_user()
    alice_items = [_candidate(alice, bulk_age_minutes=10, position=n) for n in range(3)]
    bob_items = [_candidate(bob, bulk_age_minutes=5, position=n) for n in range(3)]
    world.due = [*bob_items, *alice_items]
    for candidate in world.due:
        _track_with_admission(world, candidate, _active_job(uuid.uuid4()))

    await _drainer(world, batch=4).run_turn()

    expected = [
        alice_items[0].item.track_id,
        bob_items[0].item.track_id,
        alice_items[1].item.track_id,
        bob_items[1].item.track_id,
    ]
    assert world.admitted_item_positions == expected


async def test_item_cancelled_meanwhile_is_not_admitted(world: _World) -> None:
    user = world.register_user()
    candidate = _candidate(user)
    world.due = [candidate]
    # `lock_item` no lo devuelve: el lote se canceló entre la lectura y la clave 5.

    result = await _drainer(world).run_turn()

    assert world.admitted_item_positions == []
    assert world.transitions == []
    assert result.admitted == 0


# ---------------------------------------------------------------------------
# S5b: pasos con proveedor (identidad y materialización)
# ---------------------------------------------------------------------------


def _identity_candidate(user_id: uuid.UUID, *, attempts: int = 0, position: int = 0) -> DrainCandidate:
    item = replace(
        _item(reason=BulkDeferredReason.IDENTITY, position=position), attempts=attempts
    )
    return DrainCandidate(item=item, user_id=user_id, bulk_created_at=NOW, created_session_id=None)


def _external_candidate(user_id: uuid.UUID, video_id: str = "vid") -> DrainCandidate:
    item = replace(
        _item(reason=BulkDeferredReason.MATERIALIZATION),
        track_id=None,
        variant_key=None,
        external_video_id=video_id,
    )
    return DrainCandidate(item=item, user_id=user_id, bulk_created_at=NOW, created_session_id=None)


def _requested(state: ResolutionState) -> RequestedResolution:
    return RequestedResolution(resolution_id=uuid.uuid4(), state=state, already_open=False)


def _provider_item(world: _World, candidate: DrainCandidate) -> DrainCandidate:
    world.provider_due.append(candidate)
    world.items_by_id[candidate.item.id] = candidate.item  # type: ignore[attr-defined]
    return candidate


def _identify_setup(
    world: _World, outcome: Any, *, attempts: int = 0
) -> tuple[uuid.UUID, DrainCandidate]:
    user = world.register_user()
    candidate = _provider_item(world, _identity_candidate(user, attempts=attempts))
    assert candidate.item.track_id is not None
    world.resolutions[candidate.item.track_id] = outcome
    world.admission[candidate.item.track_id] = _active_job(uuid.uuid4())
    return user, candidate


@pytest.mark.parametrize("state", [ResolutionState.RESOLVED_AUTO, ResolutionState.RESOLVED_MANUAL])
async def test_identity_resolved_is_admitted(world: _World, state: ResolutionState) -> None:
    _, candidate = _identify_setup(world, _requested(state))

    result = await _drainer(world).run_turn()

    assert world.events == ["identify", "admit"]
    (transition,) = world.transitions
    assert transition["from_state"] is BulkItemState.DEFERRED
    assert transition["to_state"] is BulkItemState.ACTIVE
    assert transition["item_id"] == candidate.item.id
    assert result.admitted == 1


async def test_identity_already_confirmed_does_not_call_the_provider(world: _World) -> None:
    _, candidate = _identify_setup(world, _requested(ResolutionState.RESOLVED_AUTO))
    assert candidate.item.track_id is not None
    world.identity_confirmed = {candidate.item.track_id}

    await _drainer(world).run_turn()

    assert world.events == ["admit"]


async def test_identity_needs_choice_moves_to_needs_pick_with_the_resolution(
    world: _World,
) -> None:
    requested = _requested(ResolutionState.NEEDS_CHOICE)
    _identify_setup(world, requested)

    result = await _drainer(world).run_turn()

    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.NEEDS_PICK
    assert transition["resolution_id"] == requested.resolution_id
    assert world.admitted_item_positions == []
    assert result.needs_pick == 1


@pytest.mark.parametrize(
    "state", [ResolutionState.NO_CANDIDATES, ResolutionState.INSUFFICIENT_METADATA]
)
async def test_identity_without_match_fails_with_no_match(
    world: _World, state: ResolutionState
) -> None:
    _identify_setup(world, _requested(state))

    result = await _drainer(world).run_turn()

    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.FAILED
    assert transition["failure_class"] is BulkFailureClass.NO_MATCH
    assert result.failed == 1


async def test_identity_transient_failure_backs_off_and_counts_an_attempt(
    world: _World,
) -> None:
    _identify_setup(world, _requested(ResolutionState.TRANSIENT_FAILURE), attempts=1)

    result = await _drainer(world).run_turn()

    (postponed,) = world.postponed
    assert postponed["count_attempt"] is True
    # Segundo fallo: 60 s * 2.
    assert postponed["next_attempt_at"] == NOW + timedelta(seconds=120)
    assert world.transitions == []
    assert result.retry_scheduled == 1


async def test_provider_error_is_transient(world: _World) -> None:
    _identify_setup(world, UpstreamUnavailable("caído"))

    result = await _drainer(world).run_turn()

    (postponed,) = world.postponed
    assert postponed["count_attempt"] is True
    assert postponed["next_attempt_at"] == NOW + timedelta(seconds=60)
    assert result.retry_scheduled == 1


async def test_call_timeout_is_transient(world: _World) -> None:
    class _Hangs:
        async def request(self, **kwargs: Any) -> RequestedResolution:
            await asyncio.sleep(5)
            raise AssertionError("el plazo duro debía cortar la llamada")

    _identify_setup(world, None)
    drainer = _drainer(world, call_timeout=0.01)
    drainer._resolution = _Hangs()  # type: ignore[assignment]

    result = await drainer.run_turn()

    (postponed,) = world.postponed
    assert postponed["count_attempt"] is True
    assert result.retry_scheduled == 1


async def test_fifth_transient_failure_exhausts_the_item(world: _World) -> None:
    _identify_setup(world, UpstreamUnavailable("caído"), attempts=4)

    result = await _drainer(world).run_turn()

    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.FAILED
    assert transition["failure_class"] is BulkFailureClass.PROVIDER_EXHAUSTED
    assert world.postponed == []
    assert result.failed == 1


async def test_rate_limited_stops_the_provider_phase_but_not_admission(world: _World) -> None:
    alice, bob, carol = (world.register_user() for _ in range(3))
    first = _provider_item(world, _identity_candidate(alice))
    second = _provider_item(world, _identity_candidate(bob))
    assert first.item.track_id is not None and second.item.track_id is not None
    world.resolutions[first.item.track_id] = RateLimited("429")
    world.resolutions[second.item.track_id] = _requested(ResolutionState.RESOLVED_AUTO)
    waiting = _candidate(carol)
    world.due = [waiting]
    _track_with_admission(world, waiting, _active_job(uuid.uuid4()))

    # batch=2: lo saltado por el freno no gasta presupuesto.
    result = await _drainer(world, batch=2).run_turn()

    assert world.events.count("identify") == 1
    assert world.admitted_item_positions == [waiting.item.track_id]
    assert result.provider_halted is True
    assert world.postponed == [] and result.retry_scheduled == 0


async def test_provider_calls_are_spaced_at_least_the_minimum_interval(world: _World) -> None:
    for _ in range(3):
        user = world.register_user()
        candidate = _provider_item(world, _identity_candidate(user))
        assert candidate.item.track_id is not None
        world.resolutions[candidate.item.track_id] = _requested(ResolutionState.RESOLVED_AUTO)
        world.admission[candidate.item.track_id] = _active_job(uuid.uuid4())

    await _drainer(world).run_turn()

    times = world.provider_call_times
    assert len(times) == 3
    gaps = [(later - earlier).total_seconds() for earlier, later in zip(times, times[1:])]
    assert all(gap >= 6 for gap in gaps)
    assert world.sleeps == [6, 6]


async def test_item_of_a_revoked_user_does_not_reach_the_provider(world: _World) -> None:
    user = world.register_user(can_download=False)
    candidate = _provider_item(world, _identity_candidate(user))
    assert candidate.item.track_id is not None
    world.resolutions[candidate.item.track_id] = _requested(ResolutionState.RESOLVED_AUTO)

    result = await _drainer(world).run_turn()

    assert world.events == []
    assert result.cancelled_permission_revoked == 1


def _materializable(world: _World, video_id: str = "vid") -> DrainCandidate:
    user = world.register_user()
    candidate = _provider_item(world, _external_candidate(user, video_id))
    world.song_details[video_id] = SimpleNamespace(video_id=video_id)
    world.admission[world.materialized_track] = _active_job(uuid.uuid4())
    return candidate


async def test_materialization_without_network_call_does_not_wait(world: _World) -> None:
    _materializable(world)
    world.prepare_requests = 0

    await _drainer(world).run_turn()

    assert "materialize" in world.events
    assert world.sleeps == []


async def test_materialization_with_network_call_waits_the_interval(world: _World) -> None:
    _materializable(world)
    world.prepare_requests = 1

    await _drainer(world).run_turn()

    assert "materialize" in world.events
    # Una espera: la petición real, 6 s después de los detalles.
    assert world.sleeps == [6]
    assert len(world.request_times) == 1


async def test_consecutive_real_requests_stay_at_least_the_interval_apart(
    world: _World,
) -> None:
    _materializable(world, "vid-a")
    _materializable(world, "vid-b")
    world.prepare_requests = 1

    await _drainer(world).run_turn()

    times = world.request_times
    assert len(times) == 2
    assert (times[1] - times[0]).total_seconds() >= 6


async def test_materialization_audits_and_assigns_before_admitting(world: _World) -> None:
    candidate = _materializable(world)

    result = await _drainer(world).run_turn()

    assert world.events == ["details", "prepare", "materialize", "assign", "admit"]
    (assigned,) = world.assigned
    assert assigned["track_id"] == world.materialized_track
    assert assigned["variant_key"] == "variant"
    (transition,) = world.transitions
    assert transition["item_id"] == candidate.item.id
    assert transition["to_state"] is BulkItemState.ACTIVE
    assert result.admitted == 1


async def test_materialization_of_a_video_mapped_meanwhile_skips_provider_and_cap(
    world: _World,
) -> None:
    _materializable(world)
    mapped_track = uuid.uuid4()
    world.mapped_videos["vid"] = mapped_track
    world.admission[mapped_track] = _active_job(uuid.uuid4())
    world.cap_used = 10_000  # el tope no importa: no se gasta

    await _drainer(world).run_turn()

    assert world.events == ["assign", "admit"]
    assert world.assigned[0]["track_id"] == mapped_track
    assert world.postponed == []


async def test_materialization_rejected_by_d153_fails_the_item(world: _World) -> None:
    _materializable(world)
    world.rejections["vid"] = NotOfficialVideoError()

    result = await _drainer(world).run_turn()

    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.FAILED
    assert transition["failure_class"] is BulkFailureClass.MATERIALIZATION_REJECTED
    # Rechazado antes de la segunda llamada al proveedor.
    assert world.events == ["details"]
    assert result.failed == 1


async def test_cap_full_defers_until_the_oldest_row_expires_without_calling(
    world: _World,
) -> None:
    _materializable(world)
    world.cap_used = 100
    world.cap_slot = NOW + timedelta(hours=3, minutes=7)

    result = await _drainer(world, cap=100).run_turn()

    assert world.events == []
    (postponed,) = world.postponed
    assert postponed["deferred_reason"] is BulkDeferredReason.DAILY_CAP
    assert postponed["next_attempt_at"] == NOW + timedelta(hours=3, minutes=7)
    assert "count_attempt" not in postponed  # esperar al tope no es un intento
    assert result.still_deferred == 1


async def test_cap_reached_inside_the_transaction_defers_too(world: _World) -> None:
    _materializable(world)
    world.materialize_error = SearchResultDailyCapReachedError(limit=100)

    result = await _drainer(world).run_turn()

    assert world.events == ["details", "prepare", "materialize"]
    (postponed,) = world.postponed
    assert postponed["deferred_reason"] is BulkDeferredReason.DAILY_CAP
    assert postponed["next_attempt_at"] == world.cap_slot
    assert world.assigned == []
    assert result.still_deferred == 1


async def test_materialization_track_already_in_the_bulk_fulfils_the_item(
    world: _World,
) -> None:
    _materializable(world)
    world.assign_ok = False

    result = await _drainer(world).run_turn()

    assert "admit" not in world.events
    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.FULFILLED
    assert result.fulfilled == 1


# ---------------------------------------------------------------------------
# F2a: items venenosos y reparto sin inanición
# ---------------------------------------------------------------------------


async def test_unexpected_exception_on_one_item_does_not_stop_the_others(world: _World) -> None:
    users = [world.register_user() for _ in range(3)]
    candidates = [_provider_item(world, _identity_candidate(user)) for user in users]
    tracks = [c.item.track_id for c in candidates]
    assert all(track is not None for track in tracks)
    world.resolutions[tracks[0]] = RuntimeError("no es un ProviderError")  # type: ignore[index]
    for track in tracks[1:]:
        world.resolutions[track] = _requested(ResolutionState.RESOLVED_AUTO)  # type: ignore[index]
        world.admission[track] = _active_job(uuid.uuid4())  # type: ignore[index]

    result = await _drainer(world).run_turn()

    assert world.events.count("identify") == 3
    assert result.admitted == 2
    assert result.errors == 1 and result.retry_scheduled == 1
    (postponed,) = world.postponed
    assert postponed["item_id"] == candidates[0].item.id
    assert postponed["count_attempt"] is True
    assert postponed["next_attempt_at"] == NOW + timedelta(seconds=60)


async def test_database_error_after_the_provider_call_counts_an_attempt(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, candidate = _identify_setup(world, _requested(ResolutionState.RESOLVED_AUTO))

    async def failing_admit(*args: Any, **kwargs: Any) -> None:
        raise DatabaseUnavailableError("lock_timeout")

    monkeypatch.setattr(module, "admit_track", failing_admit)

    result = await _drainer(world).run_turn()

    assert world.events == ["identify"]
    (postponed,) = world.postponed
    assert postponed["item_id"] == candidate.item.id
    assert postponed["count_attempt"] is True
    assert (result.errors, result.retry_scheduled) == (1, 1)


async def test_fifth_unexpected_failure_exhausts_the_item(world: _World) -> None:
    _identify_setup(world, RuntimeError("siempre falla"), attempts=4)

    result = await _drainer(world).run_turn()

    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.FAILED
    assert transition["failure_class"] is BulkFailureClass.PROVIDER_EXHAUSTED
    assert result.failed == 1 and result.errors == 1


async def test_failure_scheduling_the_retry_is_logged_and_the_turn_goes_on(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _identify_setup(world, RuntimeError("falla"))
    idle = uuid.uuid4()
    world.idle_bulks = [idle]

    async def failing_postpone(connection: Any, **kwargs: Any) -> bool:
        raise DatabaseUnavailableError("sin base")

    monkeypatch.setattr(module.bulk_store, "postpone_item", failing_postpone)

    result = await _drainer(world).run_turn()

    assert result.errors == 1 and result.retry_scheduled == 0
    assert world.finished == [idle]


async def test_exception_in_one_settle_transition_does_not_stop_the_others(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken, fine = uuid.uuid4(), uuid.uuid4()
    world.settleable = [
        SettleCandidate(broken, JobState.AVAILABLE.value),
        SettleCandidate(fine, JobState.AVAILABLE.value),
    ]
    idle = uuid.uuid4()
    world.idle_bulks = [idle]

    async def transition_item(connection: Any, **kwargs: Any) -> bool:
        if kwargs["item_id"] == broken:
            raise RuntimeError("fila corrupta")
        world.transitions.append(kwargs)
        return True

    monkeypatch.setattr(module.bulk_store, "transition_item", transition_item)

    result = await _drainer(world).run_turn()

    assert [t["item_id"] for t in world.transitions] == [fine]
    assert (result.fulfilled, result.errors) == (1, 1)
    assert world.finished == [idle]


async def test_quota_rejections_do_not_starve_the_users_behind_them(world: _World) -> None:
    for _ in range(12):
        user = world.register_user()
        waiting = _candidate(user, bulk_age_minutes=10)
        world.due.append(waiting)
        _track_with_admission(world, waiting, _still_quota())
    late_user = world.register_user()
    late = _provider_item(world, _identity_candidate(late_user))
    assert late.item.track_id is not None
    world.resolutions[late.item.track_id] = _requested(ResolutionState.RESOLVED_AUTO)
    world.admission[late.item.track_id] = _active_job(uuid.uuid4())

    result = await _drainer(world, batch=10).run_turn()

    assert len(world.quota_locks) == 13
    assert "identify" in world.events
    assert result.admitted == 1


async def test_a_rotation_mid_turn_changes_the_next_provider_item(world: _World) -> None:
    user = world.register_user()
    first, second, third = (
        _provider_item(world, _identity_candidate(user, position=n)) for n in range(3)
    )
    for candidate in (first, second, third):
        assert candidate.item.track_id is not None
        world.resolutions[candidate.item.track_id] = _requested(ResolutionState.RESOLVED_AUTO)
        world.admission[candidate.item.track_id] = _active_job(uuid.uuid4())
    drainer = _drainer(world, batch=2)
    identified: list[uuid.UUID] = []
    original_request = drainer._resolution.request

    async def request_then_rotate(**kwargs: Any) -> RequestedResolution:
        identified.append(kwargs["track_id"])
        if len(identified) == 1:
            # El usuario rota `third` al primer puesto mientras se identifica `first`.
            rotated = [
                replace(third, item=replace(third.item, position=0)),
                replace(first, item=replace(first.item, position=1)),
                replace(second, item=replace(second.item, position=2)),
            ]
            world.provider_due[:] = rotated
        return await original_request(**kwargs)

    drainer._resolution.request = request_then_rotate  # type: ignore[method-assign]

    await drainer.run_turn()

    assert identified == [first.item.track_id, third.item.track_id]


async def test_an_item_already_processed_is_not_processed_again_if_the_reread_returns_it_first(
    world: _World,
) -> None:
    user = world.register_user()
    first, second, third = (
        _provider_item(world, _identity_candidate(user, position=n)) for n in range(3)
    )
    for candidate in (first, second, third):
        assert candidate.item.track_id is not None
        world.resolutions[candidate.item.track_id] = _requested(ResolutionState.RESOLVED_AUTO)
        world.admission[candidate.item.track_id] = _active_job(uuid.uuid4())
    drainer = _drainer(world, batch=3)
    identified: list[uuid.UUID] = []
    original_request = drainer._resolution.request

    async def request_and_reread_with_the_processed_one_first(**kwargs: Any) -> RequestedResolution:
        identified.append(kwargs["track_id"])
        # La relectura devuelve primero lo ya tratado (aún "debido" para la base).
        world.provider_due[:] = [
            first,
            replace(third, item=replace(third.item, position=1)),
            replace(second, item=replace(second.item, position=2)),
        ]
        return await original_request(**kwargs)

    drainer._resolution.request = request_and_reread_with_the_processed_one_first  # type: ignore[method-assign]

    await drainer.run_turn()

    assert identified == [first.item.track_id, third.item.track_id, second.item.track_id]


async def test_a_failed_reread_finishes_the_turn_with_the_old_list_and_warns(
    world: _World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    user = world.register_user()
    items = [_provider_item(world, _identity_candidate(user, position=n)) for n in range(2)]
    for candidate in items:
        assert candidate.item.track_id is not None
        world.resolutions[candidate.item.track_id] = _requested(ResolutionState.RESOLVED_AUTO)
        world.admission[candidate.item.track_id] = _active_job(uuid.uuid4())
    calls = 0
    original_list = module.bulk_store.list_due_provider_items

    async def list_then_fail(connection: Any, **kwargs: Any) -> list[DrainCandidate]:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise SQLAlchemyError("relectura")
        return await original_list(connection, **kwargs)

    monkeypatch.setattr(module.bulk_store, "list_due_provider_items", list_then_fail)

    with caplog.at_level(logging.WARNING, logger=module.__name__):
        await _drainer(world, batch=2).run_turn()

    assert calls >= 2
    assert world.events.count("identify") == 2
    assert any("releer" in record.getMessage() for record in caplog.records)


class _NoOwnerEngine:
    def connect(self) -> Any:
        connection = AsyncMock()
        connection.__aenter__.return_value = connection
        connection.scalar.return_value = None
        return connection


class _CreditProvider:
    def __init__(self, error: Exception) -> None:
        self._error = error

    async def get_first_artist_credit(self, video_id: str) -> None:
        raise self._error


def _use_the_real_artist_credit_step(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    plan = plan_materialization(
        SongDetails(
            video_id="vid",
            title="Shallow",
            author="Lady Gaga",
            duration_s=215,
            video_type="MUSIC_VIDEO_TYPE_ATV",
            playability_status="OK",
            channel_id="UC" + "g" * 22,
        )
    )

    async def prepare(
        engine: Any, provider: Any, details: Any, *, run_request: Any = None, artwork_store: Any = None
    ) -> object:
        return await _plan_with_artist_credit(
            _NoOwnerEngine(), _CreditProvider(error), plan, run_request  # type: ignore[arg-type]
        )

    monkeypatch.setattr(module, "prepare_materialization_plan", prepare)


async def test_a_429_on_the_artist_credit_halts_the_provider(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _materializable(world)
    _use_the_real_artist_credit_step(monkeypatch, RateLimited("429"))
    drainer = _drainer(world)
    drainer._consecutive_rate_limits = 0

    result = await drainer.run_turn()

    assert result.provider_halted is True
    assert drainer._consecutive_rate_limits == 1
    assert "materialize" not in world.events


async def test_another_provider_error_on_the_artist_credit_is_tolerated(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _materializable(world)
    _use_the_real_artist_credit_step(monkeypatch, UpstreamUnavailable("caído"))
    drainer = _drainer(world)

    result = await drainer.run_turn()

    assert result.provider_halted is False
    assert drainer._consecutive_rate_limits == 0
    assert "materialize" in world.events
    assert result.admitted == 1


async def test_start_user_rotates_across_turns(world: _World) -> None:
    users = [world.register_user() for _ in range(3)]
    firsts: list[DrainCandidate] = []
    for age, user in zip((30, 20, 10), users):
        pair = [_candidate(user, bulk_age_minutes=age, position=n) for n in range(2)]
        world.due.extend(pair)
        for candidate in pair:
            _track_with_admission(world, candidate, _active_job(uuid.uuid4()))
        firsts.append(pair[0])
    drainer = _drainer(world, batch=1)

    for _ in range(4):
        await drainer.run_turn()

    expected = [firsts[0], firsts[1], firsts[2], firsts[0]]
    assert world.admitted_item_positions == [c.item.track_id for c in expected]


# ---------------------------------------------------------------------------
# F2b: freno entre turnos, permiso tras identidad, choque de pista, attempts
# ---------------------------------------------------------------------------


async def test_rate_limit_cooldown_persists_across_turns_grows_and_resets_on_success(
    world: _World,
) -> None:
    _, candidate = _identify_setup(world, RateLimited("429"))
    assert candidate.item.track_id is not None
    track = candidate.item.track_id
    drainer = _drainer(world)
    start = world.now

    await drainer.run_turn()  # 429: freno de 60 s
    assert world.events.count("identify") == 1

    world.now = start + timedelta(seconds=30)
    skipped = await drainer.run_turn()
    assert world.events.count("identify") == 1  # sigue frenado
    assert skipped.provider_halted is True

    world.now = start + timedelta(seconds=61)
    await drainer.run_turn()  # segundo 429: ahora 120 s
    assert world.events.count("identify") == 2

    world.now = start + timedelta(seconds=61 + 100)
    await drainer.run_turn()
    assert world.events.count("identify") == 2  # 100 s < 120 s: el freno creció

    world.resolutions[track] = _requested(ResolutionState.RESOLVED_AUTO)
    world.now = start + timedelta(seconds=61 + 121)
    resumed = await drainer.run_turn()
    assert world.events.count("identify") == 3
    assert resumed.provider_halted is False

    world.resolutions[track] = RateLimited("429")
    world.now += timedelta(seconds=10)
    await drainer.run_turn()  # tras el éxito, el freno vuelve a empezar en 60 s
    world.now += timedelta(seconds=61)
    after_reset = await drainer.run_turn()
    assert world.events.count("identify") == 5
    assert after_reset.provider_halted is True


async def test_permission_revoked_between_identify_and_admit_cancels_without_admitting(
    world: _World,
) -> None:
    user, _ = _identify_setup(world, _requested(ResolutionState.RESOLVED_AUTO))
    drainer = _drainer(world)

    class _RevokesDuringCall:
        async def request(self, **kwargs: Any) -> RequestedResolution:
            world.permissions[user] = frozenset()
            return _requested(ResolutionState.RESOLVED_AUTO)

    drainer._resolution = _RevokesDuringCall()  # type: ignore[assignment]

    result = await drainer.run_turn()

    assert "admit" not in world.events
    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.CANCELLED
    assert transition["failure_class"] is BulkFailureClass.PERMISSION_REVOKED
    assert result.cancelled_permission_revoked == 1


async def test_collision_with_a_failed_sibling_still_admits_the_track(world: _World) -> None:
    _materializable(world)
    world.assign_ok = False
    world.sibling_state = BulkItemState.FAILED
    job_id = uuid.uuid4()
    world.admission[world.materialized_track] = _active_job(job_id)

    result = await _drainer(world).run_turn()

    assert world.events[-1] == "admit"
    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.ACTIVE
    assert transition["job_id"] == job_id
    assert result.admitted == 1 and result.fulfilled == 0


async def test_collision_with_a_failed_sibling_that_must_wait_is_postponed(
    world: _World,
) -> None:
    _materializable(world)
    world.assign_ok = False
    world.sibling_state = BulkItemState.CANCELLED
    world.admission[world.materialized_track] = _still_quota()

    result = await _drainer(world).run_turn()

    assert world.transitions == []
    (postponed,) = world.postponed
    assert postponed["next_attempt_at"] > world.now
    assert not postponed.get("count_attempt")
    assert result.still_deferred == 1


@pytest.mark.parametrize(
    "sibling",
    [
        BulkItemState.DEFERRED,
        BulkItemState.NEEDS_PICK,
        BulkItemState.ACTIVE,
        BulkItemState.FULFILLED,
    ],
)
async def test_collision_with_a_live_or_fulfilled_sibling_fulfils_the_item(
    world: _World, sibling: BulkItemState
) -> None:
    _materializable(world)
    world.assign_ok = False
    world.sibling_state = sibling

    result = await _drainer(world).run_turn()

    assert "admit" not in world.events
    (transition,) = world.transitions
    assert transition["to_state"] is BulkItemState.FULFILLED
    assert result.fulfilled == 1


async def test_assign_track_resets_attempts() -> None:
    executed: list[str] = []

    class _Nested:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *args: object) -> bool:
            return False

    class _RecordingConnection:
        def begin_nested(self) -> _Nested:
            return _Nested()

        async def execute(self, statement: Any, params: Any = None) -> None:
            executed.append(str(statement))

    from melora.acquisition import bulk_store as real_bulk_store

    assigned = await real_bulk_store.assign_track(
        _RecordingConnection(),  # type: ignore[arg-type]
        item_id=uuid.uuid4(),
        track_id=uuid.uuid4(),
        variant_key="v",
    )

    assert assigned is True
    assert "attempts = 0" in executed[0]


# ---------------------------------------------------------------------------
# F6a: el 429 de la identidad, el bucle del hermano y los intentos de needs_pick
# ---------------------------------------------------------------------------


async def test_rate_limited_during_request_counts_no_attempt_even_on_the_last_one(
    world: _World,
) -> None:
    # Con 4 intentos, un fallo transitorio agotaría el item; un 429 no es suyo.
    _identify_setup(world, RateLimited("429"), attempts=4)
    drainer = _drainer(world)

    result = await drainer.run_turn()

    assert world.transitions == [] and world.postponed == []
    assert result.retry_scheduled == 0 and result.failed == 0
    assert result.provider_halted is True
    assert drainer._consecutive_rate_limits == 1


async def test_transient_failure_does_not_reset_the_rate_limit_cooldown(
    world: _World,
) -> None:
    _, candidate = _identify_setup(world, RateLimited("429"))
    assert candidate.item.track_id is not None
    track = candidate.item.track_id
    drainer = _drainer(world)
    start = world.now

    await drainer.run_turn()  # 429: freno de 60 s, contador a 1
    world.now = start + timedelta(seconds=61)
    world.resolutions[track] = _requested(ResolutionState.TRANSIENT_FAILURE)
    await drainer.run_turn()  # fallo transitorio normal: cuenta intento, no reinicia
    assert world.events.count("identify") == 2
    assert drainer._consecutive_rate_limits == 1

    world.resolutions[track] = RateLimited("429")
    world.now = start + timedelta(seconds=70)
    await drainer.run_turn()  # segundo 429 seguido: 120 s y no 60 s
    assert world.events.count("identify") == 3

    world.now = start + timedelta(seconds=70 + 100)
    await drainer.run_turn()
    assert world.events.count("identify") == 3  # sigue frenado: el freno creció


def _colliding_item(
    world: _World,
    sibling: BulkItemState,
    failure_class: BulkFailureClass | None,
    admission: NewBulkItem,
) -> None:
    _materializable(world)
    world.assign_ok = False
    world.sibling_state = sibling
    world.sibling_failure_class = failure_class
    world.admission[world.materialized_track] = admission


def _identity_wait() -> NewBulkItem:
    return replace(_still_quota(), deferred_reason=BulkDeferredReason.IDENTITY)


def _needs_pick_admission() -> NewBulkItem:
    return replace(
        _still_quota(),
        state=BulkItemState.NEEDS_PICK,
        deferred_reason=None,
        resolution_id=uuid.uuid4(),
    )


@pytest.mark.parametrize(
    ("sibling", "failure_class"),
    [
        (BulkItemState.FAILED, BulkFailureClass.NO_MATCH),
        (BulkItemState.FAILED, BulkFailureClass.PROVIDER_EXHAUSTED),
        (BulkItemState.CANCELLED, None),
        (BulkItemState.CANCELLED, BulkFailureClass.PERMISSION_REVOKED),
    ],
)
@pytest.mark.parametrize("admission", [_identity_wait, _needs_pick_admission])
async def test_collision_with_a_closed_sibling_and_identity_wait_takes_the_siblings_end(
    world: _World,
    sibling: BulkItemState,
    failure_class: BulkFailureClass | None,
    admission: Any,
) -> None:
    _colliding_item(world, sibling, failure_class, admission())

    result = await _drainer(world).run_turn()

    assert world.postponed == []
    (transition,) = world.transitions
    assert transition["to_state"] is sibling
    assert transition["failure_class"] is failure_class
    assert result.still_deferred == 0 and result.needs_pick == 0


async def test_collision_with_a_closed_sibling_and_quota_wait_postpones_without_an_attempt(
    world: _World,
) -> None:
    _colliding_item(world, BulkItemState.FAILED, BulkFailureClass.NO_MATCH, _still_quota())

    result = await _drainer(world).run_turn()

    assert world.transitions == []
    (postponed,) = world.postponed
    assert not postponed.get("count_attempt")
    assert result.still_deferred == 1 and result.retry_scheduled == 0


async def test_collision_with_a_closed_sibling_and_another_wait_counts_an_attempt(
    world: _World,
) -> None:
    other = replace(_still_quota(), deferred_reason=BulkDeferredReason.DAILY_CAP)
    _colliding_item(world, BulkItemState.FAILED, BulkFailureClass.NO_MATCH, other)

    result = await _drainer(world).run_turn()

    assert world.transitions == []
    (postponed,) = world.postponed
    assert postponed["count_attempt"] is True
    assert result.retry_scheduled == 1


async def test_failing_needs_pick_item_counts_attempts_and_exhausts_on_the_fifth(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_admit(*args: Any, **kwargs: Any) -> None:
        raise DatabaseUnavailableError("lock_timeout")

    monkeypatch.setattr(module, "admit_track", failing_admit)
    user = world.register_user()
    item = replace(_item(state=BulkItemState.NEEDS_PICK), attempts=1)
    candidate = _candidate(user, item=item)
    assert item.track_id is not None
    world.needs_pick = [NeedsPickCandidate(candidate, ResolutionState.RESOLVED_MANUAL.value)]
    world.identity_confirmed = {item.track_id}
    world.items_by_id[item.id] = item  # type: ignore[attr-defined]
    drainer = _drainer(world)

    await drainer.run_turn()

    (postponed,) = world.postponed
    assert postponed["from_state"] is BulkItemState.NEEDS_PICK
    assert postponed["count_attempt"] is True
    assert postponed.get("deferred_reason") is None  # `ck_..._deferred_reason`
    assert world.transitions == []

    last = replace(item, attempts=4)
    world.needs_pick = [
        NeedsPickCandidate(replace(candidate, item=last), ResolutionState.RESOLVED_MANUAL.value)
    ]
    world.items_by_id[item.id] = last  # type: ignore[attr-defined]
    world.postponed.clear()

    result = await drainer.run_turn()

    (transition,) = world.transitions
    assert transition["from_state"] is BulkItemState.NEEDS_PICK
    assert transition["to_state"] is BulkItemState.FAILED
    assert transition["failure_class"] is BulkFailureClass.PROVIDER_EXHAUSTED
    assert world.postponed == [] and result.failed == 1
