"""Seleccion de fallidos (M24c-6 R13): con discrepancia en la primera lectura no se bloquea nada."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from melora.acquisition import failed_jobs_selection as module


def _row(job_id: uuid.UUID, user_id: uuid.UUID | None) -> SimpleNamespace:
    return SimpleNamespace(job_id=job_id, track_id=uuid.uuid4(), variant_key="v", user_id=user_id)


def _patch(monkeypatch: pytest.MonkeyPatch, rows: list) -> tuple[AsyncMock, MagicMock]:
    quota = AsyncMock()
    connection = MagicMock()
    connection.execute = AsyncMock()
    monkeypatch.setattr(module, "_read_pairs", AsyncMock(return_value=rows))
    monkeypatch.setattr(module, "lock_active_request_quota", quota)
    return quota, connection


async def test_first_read_mismatch_raises_409_before_any_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    quota, connection = _patch(
        monkeypatch, [_row(uuid.uuid4(), uuid.uuid4()), _row(uuid.uuid4(), uuid.uuid4())]
    )
    with pytest.raises(module.RetryCountChangedError) as raised:
        await module.lock_retryable_failed_jobs(connection, expected=1)
    assert raised.value.retryable_failed == 2
    quota.assert_not_awaited()
    connection.execute.assert_not_awaited()


async def test_too_many_wins_over_count_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_row(uuid.uuid4(), None) for _ in range(module.MAX_RETRY_JOBS + 1)]
    quota, connection = _patch(monkeypatch, rows)
    with pytest.raises(module.RetryTooManyError):
        await module.lock_retryable_failed_jobs(connection, expected=1)
    quota.assert_not_awaited()


async def test_empty_with_expected_zero_is_empty_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quota, connection = _patch(monkeypatch, [])
    selection = await module.lock_retryable_failed_jobs(connection, expected=0)
    assert selection.jobs == ()


async def test_empty_with_expected_positive_raises_409_with_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quota, connection = _patch(monkeypatch, [])
    with pytest.raises(module.RetryCountChangedError) as raised:
        await module.lock_retryable_failed_jobs(connection, expected=3)
    assert raised.value.retryable_failed == 0
