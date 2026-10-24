"""Calendario, lock y apagado de la pasada del actualizador de yt-dlp en el worker."""

from __future__ import annotations

import asyncio
import time

import pytest

from melora.data.advisory_lock import try_hold_ytdlp_updater_lock
from melora.worker.ytdlp_update import run_pass_if_sole_installer, run_update_loop

_INTERVAL = 0.05


async def _run_until(stop_after_calls: int, calls: list[float]) -> None:
    stop_event = asyncio.Event()

    async def update_pass() -> None:
        calls.append(time.monotonic())
        if len(calls) == stop_after_calls:
            stop_event.set()

    await asyncio.wait_for(
        run_update_loop(stop_event, interval_seconds=_INTERVAL, update_pass=update_pass), timeout=5
    )


async def test_first_pass_at_startup_then_one_per_interval_and_none_between() -> None:
    calls: list[float] = []
    started = time.monotonic()
    await _run_until(3, calls)

    assert len(calls) == 3
    assert calls[0] - started < _INTERVAL  # la primera es inmediata
    gaps = [later - earlier for earlier, later in zip(calls, calls[1:])]
    assert all(gap >= _INTERVAL * 0.9 for gap in gaps)  # ninguna entre medias


async def test_pass_that_raises_does_not_stop_the_schedule() -> None:
    stop_event = asyncio.Event()
    calls: list[int] = []

    async def update_pass() -> None:
        calls.append(1)
        if len(calls) == 2:
            stop_event.set()
        raise RuntimeError("boom")

    await asyncio.wait_for(
        run_update_loop(stop_event, interval_seconds=0.01, update_pass=update_pass), timeout=5
    )
    assert len(calls) == 2


class _FakeLock:
    def __init__(self, acquired: bool) -> None:
        self.acquired = acquired
        self.released = False

    def __call__(self):
        return self

    async def __aenter__(self) -> bool:
        return self.acquired

    async def __aexit__(self, *_exc: object) -> None:
        self.released = True


async def test_shutdown_waits_for_the_pass_and_releases_the_lock_only_after_it() -> None:
    stop_event = asyncio.Event()
    started = asyncio.Event()
    finish_pass = asyncio.Event()
    events: list[str] = []

    async def slow_pass() -> None:
        started.set()
        await finish_pass.wait()  # el hilo bloqueante de la pasada real
        events.append("pass finished")

    class _OrderedLock(_FakeLock):
        async def __aexit__(self, *_exc: object) -> None:
            events.append("lock released")
            await super().__aexit__(*_exc)

    lock = _OrderedLock(acquired=True)
    loop_task = asyncio.create_task(
        run_update_loop(
            stop_event,
            interval_seconds=3600,
            update_pass=lambda: run_pass_if_sole_installer(lock, slow_pass),
        )
    )
    await started.wait()
    stop_event.set()
    await asyncio.sleep(0.05)
    assert not loop_task.done()
    assert not lock.released  # la pasada sigue: el lock no se suelta

    finish_pass.set()
    await asyncio.wait_for(loop_task, timeout=2)
    assert events == ["pass finished", "lock released"]


async def test_cancelling_the_loop_waits_for_the_pass_before_releasing_the_lock() -> None:
    started = asyncio.Event()
    finish_pass = asyncio.Event()
    events: list[str] = []

    async def slow_pass() -> None:
        started.set()
        await finish_pass.wait()
        events.append("pass finished")

    class _OrderedLock(_FakeLock):
        async def __aexit__(self, *_exc: object) -> None:
            events.append("lock released")
            await super().__aexit__(*_exc)

    lock = _OrderedLock(acquired=True)
    loop_task = asyncio.create_task(
        run_update_loop(
            asyncio.Event(),
            interval_seconds=3600,
            update_pass=lambda: run_pass_if_sole_installer(lock, slow_pass),
        )
    )
    await started.wait()
    loop_task.cancel()
    await asyncio.sleep(0.05)
    assert not loop_task.done()
    assert not lock.released

    finish_pass.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(loop_task, timeout=2)
    assert events == ["pass finished", "lock released"]


async def test_pass_is_skipped_when_the_lock_is_not_obtained() -> None:
    lock = _FakeLock(acquired=False)
    ran: list[int] = []

    async def run_pass() -> None:
        ran.append(1)

    await run_pass_if_sole_installer(lock, run_pass)
    assert ran == []


async def test_lock_is_released_when_the_pass_raises() -> None:
    lock = _FakeLock(acquired=True)

    async def run_pass() -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await run_pass_if_sole_installer(lock, run_pass)
    assert lock.released


async def test_pass_runs_when_the_lock_is_obtained() -> None:
    lock = _FakeLock(acquired=True)
    ran: list[int] = []

    async def run_pass() -> None:
        ran.append(1)

    await run_pass_if_sole_installer(lock, run_pass)
    assert ran == [1]
    assert lock.released


class _FakeResult:
    def __init__(self, value: bool) -> None:
        self._value = value

    def scalar_one(self) -> bool:
        return self._value


class _FakeConnection:
    def __init__(self, acquired: bool) -> None:
        self._acquired = acquired
        self.statements: list[str] = []

    async def execute(self, statement, _params=None) -> _FakeResult:
        self.statements.append(str(statement))
        return _FakeResult(self._acquired)

    async def commit(self) -> None:
        self.statements.append("COMMIT")

    async def __aenter__(self) -> "_FakeConnection":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeEngine:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    def connect(self) -> _FakeConnection:
        return self._connection


async def test_real_lock_is_unlocked_after_the_body_raises() -> None:
    connection = _FakeConnection(acquired=True)
    with pytest.raises(RuntimeError):
        async with try_hold_ytdlp_updater_lock(_FakeEngine(connection)) as acquired:
            assert acquired
            raise RuntimeError("boom")
    assert any("pg_advisory_unlock" in sql for sql in connection.statements)


async def test_real_lock_commits_before_the_pass_so_the_session_is_not_idle_in_transaction() -> None:
    connection = _FakeConnection(acquired=True)
    async with try_hold_ytdlp_updater_lock(_FakeEngine(connection)) as acquired:
        assert acquired
        assert connection.statements[-1] == "COMMIT"
        assert "pg_try_advisory_lock" in connection.statements[-2]


async def test_real_lock_not_obtained_is_not_unlocked() -> None:
    connection = _FakeConnection(acquired=False)
    async with try_hold_ytdlp_updater_lock(_FakeEngine(connection)) as acquired:
        assert not acquired
    assert not any("pg_advisory_unlock" in sql for sql in connection.statements)


async def test_invalid_smoke_video_id_aborts_before_touching_anything(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from melora.acquisition.ytdlp_installer import SMOKE_VIDEO_ENV
    from melora.acquisition.ytdlp_update_pass import run_update_pass

    monkeypatch.setenv(SMOKE_VIDEO_ENV, "not a valid id!")
    touched: list[str] = []

    def fetch(*_args, **_kwargs):
        touched.append("fetch")
        raise AssertionError("must not reach PyPI")

    async def record_audit(_entry) -> None:
        touched.append("audit")

    result = await run_update_pass(
        record_audit=record_audit, root=tmp_path, fetch=fetch, is_enabled=lambda: True
    )
    assert result is None
    assert touched == []
