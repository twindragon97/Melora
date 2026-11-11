"""Reintento masivo de fallidos (M24c-6 S7e): orden de las piezas y convergencia, sin base.

Las piezas componidas ya tienen sus propias pruebas; aqui se fija la composicion.
"""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from melora.acquisition import failed_jobs_retry as module
from melora.acquisition.failed_jobs_retry import (
    FailedJobsRetry,
    FailedJobsRetryDeniedError,
    FailedJobsRetryResult,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.acquisition.failed_jobs_selection import RetryJob, RetrySelection
from melora.acquisition.store import MovedRequesters

def _engine() -> MagicMock:
    connection = MagicMock()
    connection.execute = AsyncMock()
    # `__aexit__` truthy tragaria las excepciones: se fija a False.
    connection.begin.return_value.__aexit__.return_value = False
    engine = MagicMock()
    engine.connect.return_value.__aenter__.return_value = connection
    engine.connect.return_value.__aexit__.return_value = False
    return engine


def _job() -> RetryJob:
    return RetryJob(id=uuid.uuid4(), track_id=uuid.uuid4(), variant_key="v")


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    *,
    jobs: tuple[RetryJob, ...],
    created: list[uuid.UUID | None],
    live_id: uuid.UUID | None = None,
    moved: list[MovedRequesters] | None = None,
    require: Any = None,
) -> MagicMock:
    order = MagicMock()
    mocks = {
        "require": require or AsyncMock(),
        "select": AsyncMock(return_value=RetrySelection(jobs=jobs, requester_rows=0)),
        "create": AsyncMock(side_effect=created),
        "find_live": AsyncMock(
            return_value=MagicMock(id=live_id) if live_id is not None else None
        ),
        "move": AsyncMock(side_effect=moved or []),
        "repoint": AsyncMock(return_value=0),
        "rank": AsyncMock(),
        "audit": AsyncMock(),
    }
    monkeypatch.setattr(module, "require_active_with", mocks["require"])
    monkeypatch.setattr(module.failed_jobs_selection, "lock_retryable_failed_jobs", mocks["select"])
    monkeypatch.setattr(module.store, "create_job_if_absent", mocks["create"])
    monkeypatch.setattr(module.store, "find_live_job", mocks["find_live"])
    monkeypatch.setattr(module.store, "move_requesters_to_job", mocks["move"])
    monkeypatch.setattr(module.bulk_store, "repoint_active_items_from_failed_jobs", mocks["repoint"])
    monkeypatch.setattr(module.store, "recompute_effective_rank", mocks["rank"])
    monkeypatch.setattr(module, "load_audit_actor", AsyncMock(return_value=MagicMock()))
    monkeypatch.setattr(module, "record", mocks["audit"])
    for name, mock in mocks.items():
        order.attach_mock(mock, name)
    return order


async def _retry(expected: int = 1) -> FailedJobsRetryResult:
    return await FailedJobsRetry(_engine(), MagicMock()).retry(
        actor_user_id=uuid.uuid4(), actor_session_id=uuid.uuid4(), expected=expected
    )


def _names(order: MagicMock) -> list[str]:
    return [name for name, _a, _k in order.mock_calls]


async def test_orders_require_select_create_move_repoint_rank_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = uuid.uuid4()
    order = _patch(
        monkeypatch,
        jobs=(_job(),),
        created=[uuid.uuid4()],
        moved=[MovedRequesters(row_count=1, user_ids=(user,))],
    )
    result = await _retry()
    assert _names(order) == ["require", "select", "create", "move", "repoint", "rank", "audit"]
    assert result == FailedJobsRetryResult(retried_jobs=1, requesters=1)


async def test_empty_selection_returns_zero_and_does_not_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order = _patch(monkeypatch, jobs=(), created=[])
    result = await _retry(expected=0)
    assert _names(order) == ["require", "select"]
    assert result == FailedJobsRetryResult(retried_jobs=0, requesters=0)


async def test_lost_race_uses_live_job_id_as_target(monkeypatch: pytest.MonkeyPatch) -> None:
    live_id = uuid.uuid4()
    user = uuid.uuid4()
    failed = _job()
    order = _patch(
        monkeypatch,
        jobs=(failed,),
        created=[None],
        live_id=live_id,
        moved=[MovedRequesters(row_count=2, user_ids=(user,))],
    )
    await _retry()
    assert _names(order) == [
        "require", "select", "create", "find_live", "move", "repoint", "rank", "audit",
    ]
    assert order.move.call_args.kwargs == {"from_job_id": failed.id, "to_job_id": live_id}
    assert order.repoint.call_args.kwargs["target_job_id"] == live_id
    assert order.rank.call_args.kwargs == {"user_id": user, "job_ids": [live_id]}


async def test_lost_race_without_live_job_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    order = _patch(monkeypatch, jobs=(_job(),), created=[None], live_id=None)
    # Transitorio (503 en la ruta), no un 500: el job vivo pudo terminar entre medias.
    with pytest.raises(DatabaseUnavailableError, match="transitorio"):
        await _retry()
    assert "move" not in _names(order)
    assert "audit" not in _names(order)


async def test_audit_requesters_is_sum_of_moved_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    order = _patch(
        monkeypatch,
        jobs=(_job(), _job()),
        created=[uuid.uuid4(), uuid.uuid4()],
        moved=[
            MovedRequesters(row_count=3, user_ids=(uuid.uuid4(), uuid.uuid4())),
            MovedRequesters(row_count=4, user_ids=(uuid.uuid4(),)),
        ],
    )
    result = await _retry(expected=2)
    assert result == FailedJobsRetryResult(retried_jobs=2, requesters=7)
    summary = order.audit.call_args.args[1].change_summary
    assert summary == module.ChangeSummary.failed_jobs_retried(2, 7)
    assert order.repoint.call_count == 3
    assert order.rank.call_count == 3


async def test_denied_raises_own_error_without_selecting(monkeypatch: pytest.MonkeyPatch) -> None:
    order = _patch(
        monkeypatch,
        jobs=(_job(),),
        created=[],
        require=AsyncMock(side_effect=FailedJobsRetryDeniedError),
    )
    with pytest.raises(FailedJobsRetryDeniedError):
        await _retry()
    assert _names(order) == ["require"]
