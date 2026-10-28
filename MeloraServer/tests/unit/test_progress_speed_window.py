"""M16 S1: velocidad suavizada del `ProgressNotifier` (spec §1.1) y clave `v`."""

from __future__ import annotations

import json
import uuid

import pytest

from melora.acquisition.models import JobPhase
from melora.acquisition.progress_notifier import (
    MAX_PAYLOAD_BYTES,
    SPEED_MAX_SAMPLES,
    ProgressNotifier,
    build_progress_payload,
)
from melora.realtime.listener import parse_progress_payload

_JOB_ID = uuid.UUID("11111111-2222-3333-4444-555555555555")


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


async def _noop(_payload: str) -> None:
    return None


def _setup() -> tuple[ProgressNotifier, _Clock]:
    clock = _Clock()
    notifier = ProgressNotifier(
        job_id=_JOB_ID, attempt_no=1, send=_noop, monotonic=clock
    )
    return notifier, clock


def _speed(notifier: ProgressNotifier, **kwargs: object) -> int | None:
    return json.loads(notifier.next_payload(**kwargs))["v"]  # type: ignore[arg-type]


def test_steady_speed_is_bytes_per_second_over_the_window() -> None:
    notifier, clock = _setup()
    speeds = []
    for second in range(4):
        clock.now = 100.0 + second
        speeds.append(_speed(notifier, bytes_done=second * 1000, bytes_total=None))
    assert speeds == [None, 1000, 1000, 1000]


def test_fewer_than_two_samples_is_null() -> None:
    notifier, _ = _setup()
    assert _speed(notifier, bytes_done=500, bytes_total=1000) is None


def test_less_than_one_second_of_window_is_null() -> None:
    notifier, clock = _setup()
    _speed(notifier, bytes_done=0, bytes_total=None)
    clock.now += 0.99
    assert _speed(notifier, bytes_done=5000, bytes_total=None) is None
    clock.now += 0.01
    assert _speed(notifier, bytes_done=5000, bytes_total=None) == 5000


def test_zero_delta_over_a_second_is_a_real_zero() -> None:
    notifier, clock = _setup()
    _speed(notifier, bytes_done=700, bytes_total=None)
    clock.now += 1.5
    assert _speed(notifier, bytes_done=700, bytes_total=None) == 0


def test_bytes_going_backwards_clears_the_window() -> None:
    notifier, clock = _setup()
    _speed(notifier, bytes_done=0, bytes_total=None)
    clock.now += 1.0
    assert _speed(notifier, bytes_done=4000, bytes_total=None) == 4000
    clock.now += 1.0
    assert _speed(notifier, bytes_done=100, bytes_total=None) is None
    clock.now += 1.0
    assert _speed(notifier, bytes_done=1100, bytes_total=None) == 1000


@pytest.mark.parametrize(
    "phase", [JobPhase.PROBING, JobPhase.POSTPROCESSING, JobPhase.INGESTING]
)
def test_non_fetching_phase_is_null_and_clears_the_window(phase: JobPhase) -> None:
    notifier, clock = _setup()
    _speed(notifier, bytes_done=0, bytes_total=None)
    clock.now += 2.0
    assert _speed(notifier, bytes_done=2000, bytes_total=None) == 1000
    assert _speed(notifier, phase=phase) is None
    # Bytes en una fase sin bytes tampoco producen velocidad.
    clock.now += 2.0
    assert _speed(notifier, bytes_done=9000, bytes_total=None) is None
    # Al volver a descargar, la ventana empieza de cero.
    clock.now += 1.0
    assert _speed(notifier, phase=JobPhase.FETCHING, bytes_done=9000, bytes_total=None) is None


def test_samples_older_than_four_seconds_leave_the_window() -> None:
    notifier, clock = _setup()
    _speed(notifier, bytes_done=0, bytes_total=None)
    clock.now += 3.0
    _speed(notifier, bytes_done=30_000, bytes_total=None)  # 10 kB/s hasta aquí
    clock.now += 3.0  # la muestra inicial (t=6 s atrás) sale; ref = la de 3 s
    assert _speed(notifier, bytes_done=30_300, bytes_total=None) == 100


def test_window_holds_at_most_32_samples() -> None:
    notifier, clock = _setup()
    # 100 muestras cada 0,05 s: caben en 4 s, así que sólo manda la cota de 32.
    last = None
    for index in range(100):
        clock.now = 100.0 + index * 0.05
        last = _speed(notifier, bytes_done=index * 10, bytes_total=None)
    assert len(notifier._samples) == SPEED_MAX_SAMPLES
    assert last == 200  # 10 B cada 0,05 s, medido sobre 31 intervalos


def test_payload_carries_v_and_parser_round_trips_it() -> None:
    raw = build_progress_payload(
        job_id=_JOB_ID, attempt_no=1, seq=1, bytes_done=5, bytes_total=9,
        phase=JobPhase.FETCHING, speed_bps=1234,
    )
    assert json.loads(raw)["v"] == 1234
    notice = parse_progress_payload(raw)
    assert notice is not None and notice.speed_bps == 1234


def test_largest_payload_with_speed_fits_in_300_bytes() -> None:
    raw = build_progress_payload(
        job_id=_JOB_ID, attempt_no=10**6, seq=10**9, bytes_done=2**63 - 1,
        bytes_total=2**63 - 1, phase=JobPhase.POSTPROCESSING, speed_bps=2**63 - 1,
    )
    assert len(raw.encode()) <= MAX_PAYLOAD_BYTES
