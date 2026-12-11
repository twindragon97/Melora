"""El Test de Last.fm con la puerta. Cliente y almacén falsos, sin red."""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from melora.interfaces.http.provider_probes import ProbeOutcome, probe_lastfm
from melora.interfaces.http.provider_status_reader import LastfmGateReading, ProviderStatusReading
from melora.interfaces.http.routes.admin_provider_test import build_admin_provider_test_router
from melora.lastfm.gate import GateState, LastFmGate, StopReason
from melora.lastfm.gate_store import PostgresGateStore
from melora.providers.lastfm_client import (
    Delivery,
    LastFmError,
    LastFmErrorKind,
    LastFmReadError,
    LastFmReadErrorKind,
)
from tests.unit.test_admin_provider_test_route import NOW, Env, _RecordingEngineWithBegin

LASTFM_TOKEN = "TOKEN-SECRETO-DE-LASTFM"


class RecordingGateStore:
    """Una `GateStore` falsa que solo anota qué se escribió."""

    def __init__(self) -> None:
        self.writes: list[tuple] = []

    async def read_state(self) -> GateState:
        return GateState(None, None, 0)

    async def record_stop(self, reason: StopReason) -> None:
        self.writes.append(("stop", reason))

    async def record_rate_limit(self, wait_for) -> None:
        self.writes.append(("rate_limit",))

    async def reserve_probe(self, wait_for) -> bool:
        self.writes.append(("reserve_probe",))
        return False

    async def close_breaker(self) -> None:
        self.writes.append(("close_breaker",))

    async def clear_stops(self, reasons) -> bool:
        self.writes.append(("clear_stops",))
        return False

    async def record_pro_required(self, cadence_seconds: float) -> bool:
        self.writes.append(("pro_required",))
        return True

    async def reserve_pro_probe(self, cadence_seconds: float) -> bool:
        self.writes.append(("reserve_pro_probe",))
        return False

    async def clear_pro_required(self) -> bool:
        self.writes.append(("clear_pro_required",))
        return True


def _gate(store: RecordingGateStore) -> LastFmGate:
    return LastFmGate(store, base_seconds=60.0, max_seconds=3600.0, jitter=lambda: 0.0)


def _gate_reading(stop_reason=None, rate_limited_until=None) -> ProviderStatusReading:
    gate = LastfmGateReading(stop_reason, None, rate_limited_until)
    return ProviderStatusReading(None, None, None, None, None, gate, 0)


def _lastfm_error(code: int | None, delivery: Delivery = Delivery.REJECTED) -> LastFmError:
    return LastFmError(LastFmErrorKind.UNAVAILABLE, code, delivery)


def _pro_read_ok() -> dict:
    return {"toptags": {}}


def _pro_read_error(code: int | None, kind: LastFmReadErrorKind) -> LastFmReadError:
    return LastFmReadError(kind, "artist.getTopTags", code)


def _lastfm_env(
    get_token,
    store: RecordingGateStore,
    reading=None,
    configured: bool = True,
    pro_probe=_pro_read_ok,
) -> tuple[Env, list[str]]:
    env = Env(reading=reading)
    calls: list[str] = []

    def counted() -> str:
        calls.append("get_token")
        return get_token()

    async def read_status() -> ProviderStatusReading:
        if isinstance(env.reading, Exception):
            raise env.reading
        return env.reading

    env.replace_router(
        build_admin_provider_test_router(
            read_status,
            {"lastfm": lambda: probe_lastfm(counted, pro_probe, _gate(store))},
            lambda: configured,
            now=lambda: NOW,
            monotonic=env.clock,
        )
    )
    return env, calls


async def test_lastfm_ok_discards_the_token_and_writes_nothing(caplog) -> None:
    store = RecordingGateStore()
    env, calls = _lastfm_env(lambda: LASTFM_TOKEN, store)

    with caplog.at_level(logging.DEBUG):
        response = await env.post("lastfm")

    body = response.json()
    assert (response.status_code, body["result"], body["reason"]) == (200, "ok", None)
    assert calls == ["get_token"]
    # un éxito no cierra el disyuntor ni levanta paradas; sólo quita el aviso de Pro, si lo había
    assert store.writes == [("clear_pro_required",)]
    assert LASTFM_TOKEN not in response.text
    assert LASTFM_TOKEN not in caplog.text


@pytest.mark.parametrize("stop", ["invalid_key", "bad_signature", "suspended"])
async def test_lastfm_with_a_stop_is_not_run_without_calling_nor_consuming_the_window(stop: str) -> None:
    store = RecordingGateStore()
    env, calls = _lastfm_env(lambda: LASTFM_TOKEN, store, reading=_gate_reading(stop_reason=stop))

    first = await env.post("lastfm")
    env.reading = _gate_reading()
    second = await env.post("lastfm")  # mismo instante: si el primero hubiera gastado la ventana, sería 429

    body = first.json()
    assert (body["result"], body["reason"], body["latency_ms"]) == ("not_run", "stopped", None)
    assert second.status_code == 200 and second.json()["result"] == "ok"
    assert calls == ["get_token"]


async def test_lastfm_with_open_breaker_is_not_run_even_if_the_deadline_passed() -> None:
    store = RecordingGateStore()
    reading = _gate_reading(rate_limited_until=NOW - timedelta(minutes=1))
    env, calls = _lastfm_env(lambda: LASTFM_TOKEN, store, reading=reading)

    body = (await env.post("lastfm")).json()

    assert (body["result"], body["reason"]) == ("not_run", "breaker_open")
    assert calls == [] and store.writes == []


@pytest.mark.parametrize(
    ("code", "reason", "writes"),
    [
        (10, "invalid_key", [("stop", StopReason.INVALID_KEY)]),
        (26, "suspended", [("stop", StopReason.SUSPENDED)]),
        (29, "rate_limited", [("rate_limit",)]),
        (13, "bad_signature", [("stop", StopReason.BAD_SIGNATURE)]),
        (4, "invalid_key", []),
        (16, "unexpected_response", []),
    ],
)
async def test_lastfm_errors_are_translated_and_written_to_the_gate(code: int, reason: str, writes: list) -> None:
    store = RecordingGateStore()

    def fail() -> str:
        raise _lastfm_error(code)

    env, _ = _lastfm_env(fail, store)

    body = (await env.post("lastfm")).json()

    assert (body["result"], body["reason"]) == ("failed", reason)
    assert store.writes == writes


async def test_lastfm_network_failure_is_unreachable_and_writes_nothing() -> None:
    store = RecordingGateStore()

    def fail() -> str:
        raise _lastfm_error(None, Delivery.NOT_SENT)

    env, _ = _lastfm_env(fail, store)

    body = (await env.post("lastfm")).json()

    assert (body["result"], body["reason"]) == ("failed", "unreachable")
    assert store.writes == []


async def test_lastfm_gate_write_failure_still_reports_the_result() -> None:
    class BrokenStore(RecordingGateStore):
        async def record_stop(self, reason: StopReason) -> None:
            raise OSError("down")

    def fail() -> str:
        raise _lastfm_error(10)

    env, _ = _lastfm_env(fail, BrokenStore())

    body = (await env.post("lastfm")).json()

    assert (body["result"], body["reason"]) == ("failed", "invalid_key")


async def test_lastfm_pro_required_is_failed_and_marks_the_gate() -> None:
    store = RecordingGateStore()

    def pro_read() -> dict:
        raise _pro_read_error(33, LastFmReadErrorKind.PRO_REQUIRED)

    env, calls = _lastfm_env(lambda: LASTFM_TOKEN, store, pro_probe=pro_read)

    body = (await env.post("lastfm")).json()

    assert (body["result"], body["reason"]) == ("failed", "pro_required")
    assert calls == ["get_token"]
    assert store.writes == [("pro_required",)]


async def test_lastfm_with_pro_required_already_marked_still_calls_and_is_not_not_run() -> None:
    store = RecordingGateStore()
    env, calls = _lastfm_env(
        lambda: LASTFM_TOKEN,
        store,
        reading=ProviderStatusReading(
            None, None, None, None, None, LastfmGateReading(None, None, None, NOW - timedelta(hours=3)), 0
        ),
    )

    body = (await env.post("lastfm")).json()

    assert (body["result"], body["reason"]) == ("ok", None)
    assert calls == ["get_token"]
    assert store.writes == [("clear_pro_required",)]


@pytest.mark.parametrize(
    ("code", "kind", "reason", "writes"),
    [
        (29, LastFmReadErrorKind.RATE_LIMITED, "rate_limited", [("rate_limit",)]),
        (10, LastFmReadErrorKind.INSTANCE_REJECTED, "invalid_key", [("stop", StopReason.INVALID_KEY)]),
        (26, LastFmReadErrorKind.INSTANCE_REJECTED, "suspended", [("stop", StopReason.SUSPENDED)]),
        (None, LastFmReadErrorKind.TRANSIENT, "unreachable", []),
        (None, LastFmReadErrorKind.MALFORMED, "unexpected_response", []),
    ],
)
async def test_lastfm_pro_probe_other_errors_are_translated_without_touching_the_pro_mark(
    code: int | None, kind: LastFmReadErrorKind, reason: str, writes: list
) -> None:
    store = RecordingGateStore()

    def pro_read() -> dict:
        raise _pro_read_error(code, kind)

    env, _ = _lastfm_env(lambda: LASTFM_TOKEN, store, pro_probe=pro_read)

    body = (await env.post("lastfm")).json()

    assert (body["result"], body["reason"]) == ("failed", reason)
    assert store.writes == writes


async def test_lastfm_unreadable_state_is_503_and_does_not_call() -> None:
    env, calls = _lastfm_env(lambda: LASTFM_TOKEN, RecordingGateStore(), reading=OSError("down"))

    response = await env.post("lastfm")

    assert response.status_code == 503
    assert calls == []


async def test_lastfm_without_credentials_is_not_run_not_configured() -> None:
    env, calls = _lastfm_env(lambda: LASTFM_TOKEN, RecordingGateStore(), configured=False)

    body = (await env.post("lastfm")).json()

    assert (body["result"], body["reason"]) == ("not_run", "not_configured")
    assert calls == []


async def test_lastfm_error_log_and_response_never_carry_secrets(caplog) -> None:
    def fail() -> str:
        raise LastFmError(LastFmErrorKind.UNAVAILABLE, 10, Delivery.REJECTED) from RuntimeError(LASTFM_TOKEN)

    env, _ = _lastfm_env(fail, RecordingGateStore())

    with caplog.at_level(logging.DEBUG):
        response = await env.post("lastfm")

    assert LASTFM_TOKEN not in response.text
    assert LASTFM_TOKEN not in caplog.text
    assert set(response.json()) == {"provider", "result", "reason", "latency_ms", "checked_at"}


async def test_lastfm_test_writes_only_to_the_gate_table() -> None:
    engine = _RecordingEngineWithBegin()
    gate = LastFmGate(PostgresGateStore(engine), base_seconds=60.0, max_seconds=3600.0)  # type: ignore[arg-type]

    def fail() -> str:
        raise _lastfm_error(10)

    outcome = await probe_lastfm(fail, _pro_read_ok, gate)

    assert outcome == ProbeOutcome("failed", "invalid_key")
    assert len(engine.statements) == 1
    assert engine.statements[0].startswith("UPDATE lastfm_instance_state SET")
