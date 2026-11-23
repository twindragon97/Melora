"""Pruebas del bucle nocturno: la pasada y el sueno van inyectados, sin base ni reloj real."""

from __future__ import annotations

import asyncio
import logging

import pytest

from melora.backup.backup_pass import BackupPassOutcome, BackupPassStatus
from melora.backup.nightly import run_nightly_backup_loop


class _Stop(BaseException):
    """Corta el bucle en las pruebas sin pasar por `except Exception`."""


def _sleeper(allowed_sleeps: int, intervals: list[float]):
    async def sleep(seconds: float) -> None:
        if len(intervals) >= allowed_sleeps:
            raise _Stop
        intervals.append(seconds)

    return sleep


async def _run(outcomes, allowed_sleeps=None, interval=7.0):
    calls: list[int] = []
    intervals: list[float] = []
    queue = list(outcomes)

    async def run_pass(engine, settings, keyring, **options):
        calls.append(1)
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    with pytest.raises(_Stop):
        await run_nightly_backup_loop(
            None,  # type: ignore[arg-type]
            None,  # type: ignore[arg-type]
            lambda: None,  # type: ignore[arg-type,return-value]
            run_pass=run_pass,
            interval_seconds=interval,
            sleep=_sleeper(allowed_sleeps or len(outcomes), intervals),
        )
    return calls, intervals


async def test_sleeps_before_each_pass_with_injected_interval():
    done = BackupPassOutcome(BackupPassStatus.DONE)
    calls, intervals = await _run([done, done], interval=7.0)
    assert len(calls) == 2
    assert intervals == [7.0, 7.0]


async def test_a_failing_pass_does_not_kill_the_loop(caplog):
    caplog.set_level(logging.INFO)
    done = BackupPassOutcome(BackupPassStatus.DONE)
    calls, _ = await _run([RuntimeError("secreto"), done])
    assert len(calls) == 2
    assert "backup.nightly_loop_error (RuntimeError)" in caplog.text
    assert "secreto" not in caplog.text


async def test_three_outcomes_are_logged_distinguishably(caplog):
    caplog.set_level(logging.INFO)
    await _run(
        [
            BackupPassOutcome(BackupPassStatus.DONE),
            BackupPassOutcome(BackupPassStatus.SKIPPED_LOCK_BUSY),
            BackupPassOutcome(BackupPassStatus.FAILED, error=ValueError("x")),
        ]
    )
    by_message = {record.getMessage(): record.levelno for record in caplog.records}
    assert by_message["backup.nightly_done"] == logging.INFO
    assert by_message["backup.nightly_skipped_lock_busy"] == logging.INFO
    assert by_message["backup.nightly_failed (ValueError)"] == logging.ERROR


async def test_retention_error_is_logged_without_failing_the_pass(caplog):
    caplog.set_level(logging.INFO)
    outcome = BackupPassOutcome(BackupPassStatus.DONE, retention_error=OSError("x"))
    await _run([outcome])
    assert "backup.nightly_done" in caplog.text
    assert "backup.nightly_failed" not in caplog.text
    assert "backup.nightly_retention_failed (OSError)" in caplog.text


async def test_cancellation_propagates():
    calls: list[int] = []

    async def run_pass(engine, settings, keyring, **options):
        calls.append(1)
        if len(calls) > 1:
            # Un bucle que se traga la cancelacion llega aqui: corta con un rojo legible, no con un cuelgue.
            raise _Stop
        raise asyncio.CancelledError

    async def no_sleep(seconds: float) -> None:
        return None

    # El timeout es la segunda red: sin la primera, un bucle sin cesion tampoco colgaria la bateria.
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(
            run_nightly_backup_loop(
                None,  # type: ignore[arg-type]
                None,  # type: ignore[arg-type]
                lambda: None,  # type: ignore[arg-type,return-value]
                run_pass=run_pass,
                interval_seconds=0,
                sleep=no_sleep,
            ),
            timeout=5,
        )


async def test_keyring_provider_is_called_every_lap_and_its_failure_does_not_kill_the_loop(caplog):
    caplog.set_level(logging.INFO)
    seen: list[object] = []
    laps: list[int] = []

    def provider():
        laps.append(1)
        if len(laps) == 1:
            raise RuntimeError("llavero")
        return f"keyring{len(laps)}"

    async def run_pass(engine, settings, keyring, **options):
        seen.append(keyring)
        return BackupPassOutcome(BackupPassStatus.DONE)

    intervals: list[float] = []
    with pytest.raises(_Stop):
        await run_nightly_backup_loop(
            None,  # type: ignore[arg-type]
            None,  # type: ignore[arg-type]
            provider,  # type: ignore[arg-type]
            run_pass=run_pass,
            interval_seconds=1,
            sleep=_sleeper(3, intervals),
        )
    assert len(laps) == 3
    assert seen == ["keyring2", "keyring3"]
    assert "backup.nightly_loop_error (RuntimeError)" in caplog.text
