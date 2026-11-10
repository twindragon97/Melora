"""M19 S6a: parseo estricto y bucle de escucha de `melora.realtime.listener`."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

import pytest

from melora.acquisition.models import JobPhase
from melora.acquisition.progress_notifier import build_progress_payload
from melora.realtime.listener import (
    RECONNECT_MAX_DELAY_SECONDS,
    ProgressNotice,
    RealtimeListener,
    is_valid_downloads_payload,
    parse_progress_payload,
)

JOB_ID = uuid.UUID("0b6f2d0e-1c3a-4c52-9a55-3f2f7a1e9c11")
TIMEOUT = 2.0


def _payload(**overrides: object) -> str:
    fields: dict[str, object] = {
        "j": str(JOB_ID),
        "a": 1,
        "s": 1,
        "b": 0,
        "t": None,
        "p": "fetching",
        "v": None,
    }
    fields.update(overrides)
    return json.dumps(fields, separators=(",", ":"))


# --- parseo -----------------------------------------------------------------


@pytest.mark.parametrize("phase", list(JobPhase))
def test_accepts_what_the_worker_builds(phase: JobPhase) -> None:
    raw = build_progress_payload(
        job_id=JOB_ID, attempt_no=3, seq=7, bytes_done=100, bytes_total=500, phase=phase
    )
    assert parse_progress_payload(raw) == ProgressNotice(JOB_ID, 3, 7, 100, 500, phase)


def test_accepts_null_total() -> None:
    notice = parse_progress_payload(_payload(t=None))
    assert notice is not None and notice.bytes_total is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"a": True},
        {"s": True},
        {"b": True},
        {"t": True},
        {"a": 0},
        {"s": 0},
        {"a": -1},
        {"b": -1},
        {"t": -1},
        {"a": 2**31},
        {"s": 2**31},
        {"b": 2**50 + 1},
        {"t": 2**50 + 1},
        {"a": 1.0},
        {"b": 1.5},
        {"a": "1"},
        {"b": None},
        {"j": "not-a-uuid"},
        {"j": 5},
        {"j": None},
        {"j": "{0b6f2d0e-1c3a-4c52-9a55-3f2f7a1e9c11}"},
        {"j": "0b6f2d0e1c3a4c529a553f2f7a1e9c11"},
        {"j": "0B6F2D0E-1C3A-4C52-9A55-3F2F7A1E9C11"},
        {"p": "unknown"},
        {"p": None},
        {"p": ["fetching"]},
        {"p": "FETCHING"},
    ],
)
def test_rejects_bad_field(overrides: dict[str, object]) -> None:
    assert parse_progress_payload(_payload(**overrides)) is None


def test_accepts_speed_int_zero_and_null() -> None:
    for speed in (0, 3_200_000, None):
        notice = parse_progress_payload(_payload(v=speed))
        assert notice is not None and notice.speed_bps == speed


@pytest.mark.parametrize("speed", [True, -1, 1.5, "10", 2**50 + 1, [1]])
def test_rejects_bad_speed(speed: object) -> None:
    assert parse_progress_payload(_payload(v=speed)) is None


def test_old_notice_without_speed_key_is_rejected() -> None:
    """Spec §1.3: el conjunto de claves es exacto; worker y API se despliegan juntos."""
    old = json.loads(_payload())
    del old["v"]
    assert parse_progress_payload(json.dumps(old, separators=(",", ":"))) is None


def test_rejects_extra_key() -> None:
    assert parse_progress_payload(_payload(x=1)) is None


@pytest.mark.parametrize("missing", ["j", "a", "s", "b", "t", "p", "v"])
def test_rejects_missing_key(missing: str) -> None:
    fields = json.loads(_payload())
    del fields[missing]
    assert parse_progress_payload(json.dumps(fields)) is None


def test_rejects_oversized_payload() -> None:
    raw = _payload(p="x" * 400)
    assert len(raw) > 300
    assert parse_progress_payload(raw) is None


def test_rejects_multibyte_payload_over_300_bytes_but_under_300_chars() -> None:
    # 120 caracteres de 3 bytes: 120 < 300 caracteres, 360 bytes.
    raw = _payload(p="€" * 120).encode("ascii").decode("unicode_escape")
    assert len(raw) < 300 < len(raw.encode("utf-8"))
    assert parse_progress_payload(raw) is None


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{",
        "not json",
        "[]",
        "null",
        "5",
        '"x"',
        "[" * 250,
        '{"j":"0b6f2d0e-1c3a-4c52-9a55-3f2f7a1e9c11","a":NaN,"s":1,"b":0,"t":null,"p":"fetching"}',
        # clave duplicada: la segunda `a` no puede ganar en silencio
        '{"j":"0b6f2d0e-1c3a-4c52-9a55-3f2f7a1e9c11","a":1,"a":2,"s":1,"b":0,"t":null,'
        '"p":"fetching"}',
    ],
)
def test_rejects_broken_json(raw: str) -> None:
    assert parse_progress_payload(raw) is None


def test_rejects_non_string_payload() -> None:
    assert parse_progress_payload(None) is None
    assert parse_progress_payload(b"{}") is None


def test_downloads_payload_must_be_empty() -> None:
    assert is_valid_downloads_payload("") is True
    assert is_valid_downloads_payload(" ") is False
    assert is_valid_downloads_payload("{}") is False
    assert is_valid_downloads_payload("user-id") is False
    assert is_valid_downloads_payload(None) is False


# --- bucle ------------------------------------------------------------------


class FakeConnection:
    def __init__(self) -> None:
        self.listeners: dict[str, object] = {}
        self.termination: list[object] = []
        self.executed: list[str] = []
        self.closed = False
        self.close_timeouts: list[float | None] = []
        self.close_error: Exception | None = None
        self.terminated = False
        self.ping_hangs = False
        self.ping_error: Exception | None = None

    async def execute(self, query: str, timeout: float | None = None) -> str:
        self.executed.append(query)
        if self.ping_error is not None:
            raise self.ping_error
        if self.ping_hangs:
            await asyncio.Event().wait()
        return "SELECT 1"

    def terminate(self) -> None:
        self.terminated = True

    def add_termination_listener(self, callback: object) -> None:
        self.termination.append(callback)

    async def add_listener(self, channel: str, callback: object) -> None:
        self.listeners[channel] = callback

    async def close(self, timeout: float | None = None) -> None:
        self.close_timeouts.append(timeout)
        if self.close_error is not None:
            raise self.close_error
        self.closed = True

    def deliver(self, channel: str, payload: str) -> None:
        self.listeners[channel](self, 1, channel, payload)  # type: ignore[operator]

    def drop(self) -> None:
        for callback in self.termination:
            callback(self)  # type: ignore[operator]


class Harness:
    def __init__(self, failures_before_connect: int = 0) -> None:
        self.connections: list[FakeConnection] = []
        self.downloads = 0
        self.progress: list[ProgressNotice] = []
        self.reconnects = 0
        self.sleeps: list[float] = []
        self.pending_failures = failures_before_connect

    async def connect(self) -> FakeConnection:
        if self.pending_failures:
            self.pending_failures -= 1
            raise OSError("secret-host refused")
        connection = FakeConnection()
        self.connections.append(connection)
        return connection

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await asyncio.sleep(0)

    def listener(self, **kwargs: Any) -> RealtimeListener:
        return RealtimeListener(
            connect=self.connect,
            on_downloads_changed=self._on_downloads,
            on_progress=self.progress.append,
            on_reconnect=self._on_reconnect,
            sleep=self.sleep,
            **kwargs,
        )

    def _on_downloads(self) -> None:
        self.downloads += 1

    def _on_reconnect(self) -> None:
        self.reconnects += 1

    async def wait_for_connections(self, count: int) -> FakeConnection:
        async def poll() -> None:
            while len(self.connections) < count or len(
                self.connections[count - 1].listeners
            ) < 2:
                await asyncio.sleep(0.001)

        await asyncio.wait_for(poll(), TIMEOUT)
        return self.connections[count - 1]


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, TIMEOUT)


async def test_listens_on_both_channels_and_delivers_validated_values() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    connection = await harness.wait_for_connections(1)
    assert set(connection.listeners) == {"melora_downloads", "melora_progress"}

    connection.deliver("melora_downloads", "")
    connection.deliver("melora_progress", _payload(a=2, s=5, b=10, t=20, p="ingesting"))
    await _stop(task)

    assert harness.downloads == 1
    assert harness.progress == [ProgressNotice(JOB_ID, 2, 5, 10, 20, JobPhase.INGESTING)]
    assert harness.reconnects == 0
    assert connection.closed is True


async def test_invalid_messages_are_dropped_and_the_loop_keeps_going(
    caplog: pytest.LogCaptureFixture,
) -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    connection = await harness.wait_for_connections(1)

    with caplog.at_level(logging.DEBUG):
        connection.deliver("melora_downloads", "some-user-uuid-SECRET")
        connection.deliver("melora_progress", '{"j":"SECRET-PAYLOAD"}')
        connection.deliver("melora_progress", _payload(a=True))
        connection.deliver("melora_progress", _payload(s=9))
        connection.deliver("melora_downloads", "")
    await _stop(task)

    assert harness.downloads == 1
    assert [notice.seq for notice in harness.progress] == [9]
    assert "SECRET" not in caplog.text
    assert "some-user-uuid" not in caplog.text


async def test_invalid_log_is_limited_to_one_line_per_channel_per_minute(
    caplog: pytest.LogCaptureFixture,
) -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    connection = await harness.wait_for_connections(1)
    with caplog.at_level(logging.WARNING):
        for _ in range(20):
            connection.deliver("melora_progress", "garbage")
    await _stop(task)
    discarded = [r for r in caplog.records if "inválido" in r.getMessage()]
    assert len(discarded) == 1


async def test_a_failing_callback_does_not_stop_the_listener() -> None:
    harness = Harness()
    calls: list[int] = []

    def boom() -> None:
        calls.append(1)
        raise RuntimeError("callback bug")

    listener = RealtimeListener(
        connect=harness.connect,
        on_downloads_changed=boom,
        on_progress=harness.progress.append,
        on_reconnect=harness._on_reconnect,
        sleep=harness.sleep,
    )
    task = asyncio.create_task(listener.run())
    connection = await harness.wait_for_connections(1)
    connection.deliver("melora_downloads", "")
    connection.deliver("melora_downloads", "")
    connection.deliver("melora_progress", _payload())
    await _stop(task)
    assert calls == [1, 1]
    assert len(harness.progress) == 1


async def test_lost_connection_reconnects_listens_again_and_signals_resync() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    first = await harness.wait_for_connections(1)
    assert harness.reconnects == 0

    first.drop()
    second = await harness.wait_for_connections(2)
    assert first.closed is True
    assert set(second.listeners) == {"melora_downloads", "melora_progress"}
    assert harness.reconnects == 1
    assert harness.sleeps == [1.0]

    second.deliver("melora_downloads", "")
    await _stop(task)
    assert harness.downloads == 1


async def test_on_listening_is_called_on_the_first_connection_and_on_every_reconnection() -> None:
    harness = Harness()
    listening: list[int] = []
    listener = harness.listener(on_listening=lambda: listening.append(1))
    task = asyncio.create_task(listener.run())
    first = await harness.wait_for_connections(1)
    assert listening == [1]
    assert harness.reconnects == 0

    first.drop()
    await harness.wait_for_connections(2)
    await _stop(task)
    assert listening == [1, 1]
    assert harness.reconnects == 1


async def test_failed_connects_back_off_from_1_to_30_seconds_then_resync() -> None:
    harness = Harness(failures_before_connect=8)
    task = asyncio.create_task(harness.listener().run())
    await harness.wait_for_connections(1)
    await _stop(task)

    assert harness.sleeps == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]
    assert max(harness.sleeps) == RECONNECT_MAX_DELAY_SECONDS
    assert harness.reconnects == 1


async def test_backoff_resets_after_a_successful_listen() -> None:
    harness = Harness(failures_before_connect=3)
    task = asyncio.create_task(harness.listener().run())
    first = await harness.wait_for_connections(1)
    assert harness.sleeps == [1.0, 2.0, 4.0]

    first.drop()
    await harness.wait_for_connections(2)
    await _stop(task)
    assert harness.sleeps == [1.0, 2.0, 4.0, 1.0]


async def test_connect_error_text_is_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    harness = Harness(failures_before_connect=1)
    with caplog.at_level(logging.DEBUG):
        task = asyncio.create_task(harness.listener().run())
        await harness.wait_for_connections(1)
        await _stop(task)
    assert "secret-host" not in caplog.text
    assert "OSError" in caplog.text


# --- conexión medio abierta y cierre acotado (R6) ------------------------------


async def test_a_ping_that_times_out_reconnects_and_signals_resync() -> None:
    harness = Harness()
    task = asyncio.create_task(
        harness.listener(ping_interval_seconds=0.01, ping_timeout_seconds=0.01).run()
    )
    first = await harness.wait_for_connections(1)
    first.ping_hangs = True  # el TCP murió sin cierre: el ping no vuelve

    second = await harness.wait_for_connections(2)
    await _stop(task)

    assert first.executed == ["SELECT 1"]
    assert first.closed is True
    assert second is not first
    assert harness.reconnects == 1


async def test_a_ping_that_errors_reconnects_without_logging_its_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    harness = Harness()
    with caplog.at_level(logging.DEBUG):
        task = asyncio.create_task(
            harness.listener(ping_interval_seconds=0.01, ping_timeout_seconds=0.5).run()
        )
        first = await harness.wait_for_connections(1)
        first.ping_error = OSError("secret-host reset")
        await harness.wait_for_connections(2)
        await _stop(task)
    assert harness.reconnects == 1
    assert "secret-host" not in caplog.text
    assert "OSError" in caplog.text


async def test_a_healthy_ping_changes_nothing() -> None:
    harness = Harness()
    task = asyncio.create_task(
        harness.listener(ping_interval_seconds=0.01, ping_timeout_seconds=0.5).run()
    )
    first = await harness.wait_for_connections(1)

    async def pinged_three_times() -> None:
        while len(first.executed) < 3:
            await asyncio.sleep(0.001)

    await asyncio.wait_for(pinged_three_times(), TIMEOUT)
    await _stop(task)

    assert len(harness.connections) == 1
    assert harness.reconnects == 0
    assert set(first.executed) == {"SELECT 1"}


async def test_close_has_a_deadline_and_falls_back_to_terminate() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    connection = await harness.wait_for_connections(1)
    connection.close_error = asyncio.TimeoutError()

    await _stop(task)

    assert connection.close_timeouts == [5.0]
    assert connection.terminated is True


async def test_close_that_works_does_not_terminate() -> None:
    harness = Harness()
    task = asyncio.create_task(harness.listener().run())
    connection = await harness.wait_for_connections(1)
    await _stop(task)
    assert connection.close_timeouts == [5.0]
    assert connection.terminated is False
