"""`BulkDrainer.run_turn` (M14 S5a), sin base real.

Orquestación: `bulk_store`, `store`, `matching_store`, `admit_track` y la clave 9
se sustituyen por dobles que anotan las llamadas. Que el SQL haga lo que dice se
prueba en integración (S5-IT).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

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
from melora.matching.models import ResolutionState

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
        self.purge_cutoffs: list[datetime] = []
        self.finished: list[uuid.UUID] = []
        self.lock_attempts = 0
        self.due_query: dict[str, Any] = {}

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

    async def try_lock(connection: Any) -> bool:
        world.lock_attempts += 1
        return world.lock_acquired

    async def list_settleable_items(connection: Any, *, limit: int) -> list[SettleCandidate]:
        return world.settleable

    async def list_needs_pick_items(connection: Any) -> list[NeedsPickCandidate]:
        return world.needs_pick

    async def list_due_deferred_items(
        connection: Any, *, now: datetime, per_user_limit: int
    ) -> list[DrainCandidate]:
        world.due_query = {"now": now, "per_user_limit": per_user_limit}
        return world.due

    async def list_idle_active_bulk_ids(connection: Any) -> list[uuid.UUID]:
        return world.idle_bulks

    async def mark_bulk_finished(connection: Any, *, bulk_id: uuid.UUID) -> bool:
        world.finished.append(bulk_id)
        return True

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
        return world.admission[track_id]

    world.items_by_id = items_by_id  # type: ignore[attr-defined]
    monkeypatch.setattr(module, "try_acquire_bulk_drainer_lock", try_lock)
    monkeypatch.setattr(module, "admit_track", admit_track)
    monkeypatch.setattr(
        module,
        "bulk_store",
        SimpleNamespace(
            list_settleable_items=list_settleable_items,
            list_needs_pick_items=list_needs_pick_items,
            list_due_deferred_items=list_due_deferred_items,
            list_idle_active_bulk_ids=list_idle_active_bulk_ids,
            mark_bulk_finished=mark_bulk_finished,
            purge_closed_bulks=purge_closed_bulks,
            read_user_standing=read_user_standing,
            transition_item=transition_item,
            lock_item=lock_item,
        ),
    )
    monkeypatch.setattr(module, "store", SimpleNamespace(lock_active_request_quota=lock_quota))
    monkeypatch.setattr(
        module, "matching_store", SimpleNamespace(confirmed_identity_of=confirmed_identity_of)
    )
    return world


def _drainer(world: _World, *, batch: int = 10, purge_after_days: int = 30) -> BulkDrainer:
    permission_store = AsyncMock()

    async def load(user_id: uuid.UUID, role: object) -> EffectivePermissions:
        if user_id not in world.permissions:
            raise UnknownUserError(str(user_id))
        return EffectivePermissions(permissions=world.permissions[user_id], version=1)

    permission_store.load = load
    return BulkDrainer(
        engine=_Engine(),  # type: ignore[arg-type]
        acquisition=AsyncMock(),
        permission_store=permission_store,
        settings=BulkDrainSettings(batch=batch, purge_after_days=purge_after_days),
        clock=lambda: NOW,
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
