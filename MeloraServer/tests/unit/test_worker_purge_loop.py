"""El bucle del worker ejecuta la purga de retención sin que un fallo lo tumbe.

ADR-0006 §13.5 exige retención; `audit/retention.py` la implementa; este bucle
es lo que la hace correr. Las propiedades que importan son tres: la purga
sigue su calendario (no corre en cada latido), una purga rota no mata al worker
ni se calla, y el apagado no espera al intervalo de purga.

El calendario se prueba con un reloj falso que avanza una cantidad fija por
cada lectura, y la purga es una función falsa: ninguna prueba duerme de verdad
más allá del milisegundo del latido.
"""

from __future__ import annotations

import asyncio
import logging

import pytest

from melora.audit.retention import PurgeResult
from melora.platform.config import ConfigurationError, load_settings
from melora.worker.main import run_idle_loop

_NOTHING_PURGED = PurgeResult(0, None, None)
_HEARTBEAT_MESSAGE = "heartbeat"

# Con pasos de 600 s y un intervalo de 3600 s, la lectura n del reloj devuelve
# 600 * n, y la purga cae en las iteraciones 1, 7 y 13 (la primera es inmediata;
# las siguientes, seis latidos después).
_CLOCK_STEP_SECONDS = 600
_PURGE_INTERVAL_SECONDS = 3600
_ITERATIONS = 13
_EXPECTED_PURGES = 3


class _SteppingClock:
    """Reloj falso: la lectura n devuelve `step * n` y activa la parada tras la última iteración.

    La lectura 0 es la del arranque del bucle; cada iteración lee una vez.
    """

    def __init__(self, stop_event: asyncio.Event, *, iterations: int) -> None:
        self._stop_event = stop_event
        self._iterations = iterations
        self._reads = 0

    def __call__(self) -> float:
        now = float(_CLOCK_STEP_SECONDS * self._reads)
        if self._reads == self._iterations:
            self._stop_event.set()
        self._reads += 1
        return now


def _heartbeats(caplog: pytest.LogCaptureFixture) -> int:
    return sum(1 for record in caplog.records if _HEARTBEAT_MESSAGE in record.getMessage())


async def _run_scheduled_loop(purge) -> None:
    stop_event = asyncio.Event()
    await run_idle_loop(
        stop_event,
        heartbeat_interval_seconds=0.001,
        purge_interval_seconds=_PURGE_INTERVAL_SECONDS,
        purge=purge,
        monotonic=_SteppingClock(stop_event, iterations=_ITERATIONS),
    )


async def test_purge_runs_on_its_own_schedule_and_not_on_every_heartbeat(
    caplog: pytest.LogCaptureFixture,
) -> None:
    purge_calls = 0

    async def purge() -> PurgeResult:
        nonlocal purge_calls
        purge_calls += 1
        return _NOTHING_PURGED

    with caplog.at_level(logging.INFO):
        await _run_scheduled_loop(purge)

    assert _heartbeats(caplog) == _ITERATIONS
    assert purge_calls == _EXPECTED_PURGES


async def test_a_failing_purge_leaves_the_worker_alive_and_logs_an_error_every_time(
    caplog: pytest.LogCaptureFixture,
) -> None:
    purge_calls = 0

    async def purge() -> PurgeResult:
        nonlocal purge_calls
        purge_calls += 1
        raise RuntimeError("la base de datos no responde")

    with caplog.at_level(logging.INFO):
        await _run_scheduled_loop(purge)  # no debe propagar la excepción

    assert _heartbeats(caplog) == _ITERATIONS
    assert purge_calls == _EXPECTED_PURGES
    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    # Un ERROR por intento fallido, no uno solo: un fallo de un mes tiene que
    # verse cada vez, y con la traza para poder diagnosticarlo.
    assert len(errors) == _EXPECTED_PURGES
    assert all(record.exc_info is not None for record in errors)
    assert "la base de datos no responde" in caplog.text


async def test_a_purge_that_recovers_after_failing_keeps_its_schedule() -> None:
    results: list[object] = [RuntimeError("fallo transitorio"), _NOTHING_PURGED, _NOTHING_PURGED]
    purge_calls = 0

    async def purge() -> PurgeResult:
        nonlocal purge_calls
        purge_calls += 1
        outcome = results.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome  # type: ignore[return-value]

    await _run_scheduled_loop(purge)

    assert purge_calls == _EXPECTED_PURGES


async def test_shutdown_does_not_wait_for_the_heartbeat_or_the_purge_interval() -> None:
    stop_event = asyncio.Event()
    first_purge_done = asyncio.Event()

    async def purge() -> PurgeResult:
        first_purge_done.set()
        return _NOTHING_PURGED

    loop_task = asyncio.create_task(
        run_idle_loop(
            stop_event,
            heartbeat_interval_seconds=3600,
            purge_interval_seconds=3600,
            purge=purge,
        )
    )
    await asyncio.wait_for(first_purge_done.wait(), timeout=1)

    stop_event.set()

    # Si el bucle esperara a un intervalo, esto agotaría el tiempo: la espera
    # de una hora está en `stop_event.wait()`, y activarlo la corta.
    await asyncio.wait_for(loop_task, timeout=1)


async def test_cancelling_the_loop_is_not_swallowed_by_the_purge_error_handler() -> None:
    """`CancelledError` no es un fallo de purga: tiene que seguir propagándose."""
    stop_event = asyncio.Event()
    purge_started = asyncio.Event()

    async def purge() -> PurgeResult:
        purge_started.set()
        await asyncio.sleep(3600)
        return _NOTHING_PURGED

    loop_task = asyncio.create_task(
        run_idle_loop(
            stop_event,
            heartbeat_interval_seconds=3600,
            purge_interval_seconds=3600,
            purge=purge,
        )
    )
    await asyncio.wait_for(purge_started.wait(), timeout=1)

    loop_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(loop_task, timeout=1)


def _set_required_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "MELORA_DB_HOST": "postgres",
        "MELORA_DB_PORT": "5432",
        "MELORA_DB_NAME": "melora",
        "MELORA_DB_OWNER_USER": "melora_owner",
        "MELORA_DB_APP_USER": "melora_app",
        "MELORA_DB_WORKER_USER": "melora_worker",
    }.items():
        monkeypatch.setenv(name, value)


def test_audit_purge_interval_defaults_to_one_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_required_environment(monkeypatch)
    monkeypatch.delenv("MELORA_AUDIT_PURGE_INTERVAL_SECONDS", raising=False)

    assert load_settings().audit_purge_interval_seconds == 3600


def test_an_empty_audit_purge_interval_counts_as_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    """`docker-compose.yml` pasa el ajuste como `${VAR:-}`: sin configurar llega vacío."""
    _set_required_environment(monkeypatch)
    monkeypatch.setenv("MELORA_AUDIT_PURGE_INTERVAL_SECONDS", "")

    assert load_settings().audit_purge_interval_seconds == 3600


def test_audit_purge_interval_can_be_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_required_environment(monkeypatch)
    monkeypatch.setenv("MELORA_AUDIT_PURGE_INTERVAL_SECONDS", "120")

    assert load_settings().audit_purge_interval_seconds == 120


@pytest.mark.parametrize("raw", ["0", "-5", "abc"])
def test_an_invalid_audit_purge_interval_is_rejected(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    _set_required_environment(monkeypatch)
    monkeypatch.setenv("MELORA_AUDIT_PURGE_INTERVAL_SECONDS", raw)

    with pytest.raises(ConfigurationError):
        load_settings()
