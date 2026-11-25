"""Pruebas del bucle nocturno: la pasada, el sueno y el reloj van inyectados, sin base ni espera real."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from pathlib import Path

import pytest

from melora.backup.backup_pass import BackupPassOutcome, BackupPassStatus
from melora.backup.nightly import NightlyResultMemory, backup_instant, run_nightly_backup_loop

_TIMEOUT_SECONDS = 5
_DONE = BackupPassOutcome(BackupPassStatus.DONE)
_PLUS_TWO = timezone(timedelta(hours=2))
_MINUS_FIVE = timezone(timedelta(hours=-5))


class _Stop(BaseException):
    """Corta el bucle en las pruebas sin pasar por `except Exception`."""


class _MadridLike2025(tzinfo):
    """Zona con cambio de hora SOLO en 2025 (el entorno no trae tzdata). Reglas como las de Madrid:
    30 mar 02:00 -> 03:00 (la hora 02:xx no existe) y 26 oct 03:00 -> 02:00 (la hora 02:xx existe dos veces).
    """

    _SPRING_GAP_END = datetime(2025, 3, 30, 3)
    _FALL_AMBIGUOUS_START = datetime(2025, 10, 26, 2)
    _FALL_AMBIGUOUS_END = datetime(2025, 10, 26, 3)
    _SPRING_UTC = datetime(2025, 3, 30, 1)
    _FALL_UTC = datetime(2025, 10, 26, 1)

    def utcoffset(self, dt):
        wall = dt.replace(tzinfo=None)
        if wall < self._SPRING_GAP_END:
            return timedelta(hours=1)
        if wall < self._FALL_AMBIGUOUS_START:
            return timedelta(hours=2)
        if wall < self._FALL_AMBIGUOUS_END:
            return timedelta(hours=1) if dt.fold else timedelta(hours=2)
        return timedelta(hours=1)

    def dst(self, dt):
        return self.utcoffset(dt) - timedelta(hours=1)

    def tzname(self, dt):
        return "TEST"

    def fromutc(self, dt):
        utc = dt.replace(tzinfo=None)
        if utc < self._SPRING_UTC:
            return (utc + timedelta(hours=1)).replace(tzinfo=self)
        if utc < self._FALL_UTC:
            return (utc + timedelta(hours=2)).replace(tzinfo=self)
        wall = (utc + timedelta(hours=1)).replace(tzinfo=self)
        in_second_pass = utc < self._FALL_UTC + timedelta(hours=1)
        return wall.replace(fold=1) if in_second_pass else wall


class _Simulation:
    """Reloj que solo avanza al dormir: cada sueno lleva el reloj exactamente al instante pedido."""

    def __init__(self, start: datetime, last_backup: datetime | None, outcomes=None):
        self.now = start
        self.last_backup = last_backup
        self.queue = list(outcomes or [])
        self.events: list[str] = []
        self.sleeps: list[float] = []
        self.keyrings: list[object] = []

    def clock(self) -> datetime:
        return self.now

    async def last_good_backup_at(self) -> datetime | None:
        return self.last_backup

    async def run_pass(self, engine, settings, keyring, **options):
        self.events.append("pass")
        self.keyrings.append(keyring)
        item = self.queue.pop(0) if self.queue else _DONE
        if isinstance(item, BaseException):
            raise item
        return item

    def sleeper(self, allowed_sleeps: int):
        async def sleep(seconds: float) -> None:
            if len(self.sleeps) >= allowed_sleeps:
                raise _Stop
            self.events.append("sleep")
            self.sleeps.append(seconds)
            self.now += timedelta(seconds=seconds)

        return sleep


async def _run(
    sim: _Simulation, allowed_sleeps: int, *, zone=_PLUS_TWO, run_hour=3, keyring_provider=None, memory=None
):
    with pytest.raises(_Stop):
        await asyncio.wait_for(
            run_nightly_backup_loop(
                None,  # type: ignore[arg-type]
                None,  # type: ignore[arg-type]
                keyring_provider or (lambda: None),  # type: ignore[arg-type,return-value]
                last_good_backup_at=sim.last_good_backup_at,
                run_pass=sim.run_pass,
                run_hour=run_hour,
                clock=sim.clock,
                zone=zone,
                sleep=sim.sleeper(allowed_sleeps),
                memory=memory,
            ),
            timeout=_TIMEOUT_SECONDS,
        )


def _up_to_date_sim(**kwargs) -> _Simulation:
    # 22:00 locales (UTC+2) del 10 jun, con una copia de hace una hora: el hueco de hoy esta cubierto.
    start = datetime(2025, 6, 10, 20, tzinfo=UTC)
    return _Simulation(start, start - timedelta(hours=1), **kwargs)


async def test_sleeps_until_next_three_am_local_then_every_day():
    sim = _up_to_date_sim()
    await _run(sim, 2)
    # 22:00 local -> 03:00 local son 5 h; de ahi, 24 h. En UTC serian 03:00Z (7 h): no es lo que se pide.
    assert sim.sleeps == [5 * 3600, 24 * 3600]
    assert sim.events == ["sleep", "pass", "sleep", "pass"]


async def test_before_three_am_the_same_night_is_chosen():
    start = datetime(2025, 6, 9, 23, tzinfo=UTC)  # 01:00 local del 10
    sim = _Simulation(start, start - timedelta(hours=2))
    await _run(sim, 1)
    assert sim.sleeps == [2 * 3600]


async def test_startup_without_any_backup_runs_a_pass_before_the_first_sleep():
    sim = _Simulation(datetime(2025, 6, 10, 20, tzinfo=UTC), None)
    await _run(sim, 1)
    assert sim.events == ["pass", "sleep", "pass"]


async def test_startup_with_todays_backup_does_not_run_a_pass():
    sim = _up_to_date_sim()
    await _run(sim, 1)
    assert sim.events == ["sleep", "pass"]


async def test_startup_with_a_backup_older_than_the_last_slot_runs_a_pass():
    start = datetime(2025, 6, 10, 20, tzinfo=UTC)
    # El hueco de hoy fue a las 01:00Z; la copia es de ayer.
    sim = _Simulation(start, datetime(2025, 6, 9, 20, tzinfo=UTC))
    await _run(sim, 1)
    assert sim.events[0] == "pass"


async def test_startup_before_todays_slot_relies_on_yesterdays_backup():
    start = datetime(2025, 6, 9, 23, tzinfo=UTC)  # 01:00 local: el hueco de hoy aun no llego
    sim = _Simulation(start, datetime(2025, 6, 9, 1, 30, tzinfo=UTC))  # copia del hueco de ayer (03:30 local)
    await _run(sim, 1)
    assert sim.events == ["sleep", "pass"]


async def test_utc_date_does_not_decide_if_the_day_was_done():
    # UTC-5: el hueco es 08:00Z. Ahora son las 23:30 locales del 10 (04:30Z del 11) y la copia es de las 03:30
    # locales del 10 (08:30Z del 10): ya hecha, aunque la FECHA UTC de ahora (11) y la de la copia (10) difieran.
    start = datetime(2025, 6, 11, 4, 30, tzinfo=UTC)
    sim = _Simulation(start, datetime(2025, 6, 10, 8, 30, tzinfo=UTC))
    await _run(sim, 1, zone=_MINUS_FIVE)
    assert sim.events == ["sleep", "pass"]


async def test_a_failing_startup_check_still_makes_a_backup(caplog):
    caplog.set_level(logging.INFO)
    sim = _up_to_date_sim()

    async def broken() -> datetime | None:
        raise OSError("disco")

    sim.last_good_backup_at = broken  # type: ignore[method-assign]
    await _run(sim, 1)
    assert sim.events[0] == "pass"
    assert "backup.nightly_startup_check_error (OSError)" in caplog.text
    assert "disco" not in caplog.text


async def test_spring_forward_runs_once_that_day_when_the_slot_hour_does_not_exist():
    zone = _MadridLike2025()
    # 29 mar 12:00 local (11:00Z). 02:00 del 30 no existe: se resuelve a las 03:00 CEST = 01:00Z (14 h).
    start = datetime(2025, 3, 29, 11, tzinfo=UTC)
    sim = _Simulation(start, start - timedelta(hours=1))
    await _run(sim, 3, zone=zone, run_hour=2)
    # Dia 30 una sola copia; el 31 las 02:00 CEST son 00:00Z, 23 h despues; el 1 abr, 24 h.
    assert sim.sleeps == [14 * 3600, 23 * 3600, 24 * 3600]
    assert sim.events.count("pass") == 3


async def test_fall_back_runs_once_that_day_when_the_slot_hour_exists_twice():
    zone = _MadridLike2025()
    # 25 oct 12:00 local CEST (10:00Z). 02:00 del 26 aparece dos veces: se usa la primera (00:00Z, 14 h).
    start = datetime(2025, 10, 25, 10, tzinfo=UTC)
    sim = _Simulation(start, start - timedelta(hours=1))
    await _run(sim, 2, zone=zone, run_hour=2)
    # Tras la copia (primera aparicion) el siguiente hueco es el 27 a las 02:00 CET = 01:00Z (25 h):
    # la segunda aparicion de las 02:00 del 26 no dispara otra copia.
    assert sim.sleeps == [14 * 3600, 25 * 3600]
    assert sim.events == ["sleep", "pass", "sleep", "pass"]


async def test_waking_a_few_ms_early_does_not_repeat_the_slot():
    sim = _up_to_date_sim()
    real_sleep = sim.sleeper(2)

    async def early_sleep(seconds: float) -> None:
        await real_sleep(seconds - 0.05)

    with pytest.raises(_Stop):
        await asyncio.wait_for(
            run_nightly_backup_loop(
                None,  # type: ignore[arg-type]
                None,  # type: ignore[arg-type]
                lambda: None,  # type: ignore[arg-type,return-value]
                last_good_backup_at=sim.last_good_backup_at,
                run_pass=sim.run_pass,
                clock=sim.clock,
                zone=_PLUS_TWO,
                sleep=early_sleep,
            ),
            timeout=_TIMEOUT_SECONDS,
        )
    assert sim.sleeps[1] > 23 * 3600


async def test_a_failing_pass_does_not_kill_the_loop(caplog):
    caplog.set_level(logging.INFO)
    sim = _up_to_date_sim(outcomes=[RuntimeError("secreto"), _DONE])
    await _run(sim, 2)
    assert sim.events.count("pass") == 2
    assert "backup.nightly_loop_error (RuntimeError)" in caplog.text
    assert "secreto" not in caplog.text


async def test_three_outcomes_are_logged_distinguishably(caplog):
    caplog.set_level(logging.INFO)
    sim = _up_to_date_sim(
        outcomes=[
            BackupPassOutcome(BackupPassStatus.DONE),
            BackupPassOutcome(BackupPassStatus.SKIPPED_LOCK_BUSY),
            BackupPassOutcome(BackupPassStatus.FAILED, error=ValueError("x")),
        ]
    )
    await _run(sim, 3)
    by_message = {record.getMessage(): record.levelno for record in caplog.records}
    assert by_message["backup.nightly_done"] == logging.INFO
    assert by_message["backup.nightly_skipped_lock_busy"] == logging.INFO
    assert by_message["backup.nightly_failed (ValueError)"] == logging.ERROR


# Cada miembro de BackupPassStatus tiene su mensaje y su nivel. Anadir un miembro sin entrada aqui rompe
# `test_every_status_has_an_expected_log_entry`; anadirlo aqui sin rama en el bucle rompe la parametrizada.
_EXPECTED_LOG_BY_STATUS = {
    BackupPassStatus.DONE: ("backup.nightly_done", logging.INFO),
    BackupPassStatus.SKIPPED_LOCK_BUSY: ("backup.nightly_skipped_lock_busy", logging.INFO),
    BackupPassStatus.SKIPPED_RESTORE_PENDING: ("backup.nightly_skipped_restore_pending", logging.WARNING),
    BackupPassStatus.SKIPPED_RESTORE_UNVERIFIABLE: ("backup.nightly_skipped_restore_unverifiable", logging.ERROR),
    BackupPassStatus.SKIPPED_ATTEMPT_MARK_UNWRITABLE: (
        "backup.nightly_skipped_attempt_mark_unwritable",
        logging.ERROR,
    ),
    BackupPassStatus.FAILED: ("backup.nightly_failed (ValueError)", logging.ERROR),
}


def test_every_status_has_an_expected_log_entry():
    assert set(_EXPECTED_LOG_BY_STATUS) == set(BackupPassStatus)


@pytest.mark.parametrize("status", list(BackupPassStatus))
async def test_every_status_is_logged_with_its_own_event(status, caplog):
    caplog.set_level(logging.INFO)
    error = ValueError("x") if status is BackupPassStatus.FAILED else None
    sim = _up_to_date_sim(outcomes=[BackupPassOutcome(status, error=error)])
    await _run(sim, 1)
    message, level = _EXPECTED_LOG_BY_STATUS[status]
    records = [(record.getMessage(), record.levelno) for record in caplog.records if "nightly" in record.getMessage()]
    assert records == [(message, level)]


async def test_attempt_mark_and_partial_sweep_errors_are_logged_without_failing_the_pass(caplog):
    caplog.set_level(logging.INFO)
    outcome = BackupPassOutcome(
        BackupPassStatus.DONE, attempt_mark_error=OSError("x"), partial_sweep_error=PermissionError("secreto")
    )
    await _run(_up_to_date_sim(outcomes=[outcome]), 1)
    assert "backup.nightly_done" in caplog.text
    assert "backup.nightly_failed" not in caplog.text
    assert "backup.nightly_attempt_mark_failed (OSError)" in caplog.text
    assert "backup.nightly_partial_sweep_failed (PermissionError)" in caplog.text
    assert "secreto" not in caplog.text


async def test_retention_error_is_logged_without_failing_the_pass(caplog):
    caplog.set_level(logging.INFO)
    sim = _up_to_date_sim(outcomes=[BackupPassOutcome(BackupPassStatus.DONE, retention_error=OSError("x"))])
    await _run(sim, 1)
    assert "backup.nightly_done" in caplog.text
    assert "backup.nightly_failed" not in caplog.text
    assert "backup.nightly_retention_failed (OSError)" in caplog.text


async def test_cancellation_propagates():
    sim = _up_to_date_sim()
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
                last_good_backup_at=sim.last_good_backup_at,
                run_pass=run_pass,
                clock=sim.clock,
                zone=_PLUS_TWO,
                sleep=no_sleep,
            ),
            timeout=_TIMEOUT_SECONDS,
        )


async def test_keyring_provider_is_called_every_pass_and_its_failure_does_not_kill_the_loop(caplog):
    caplog.set_level(logging.INFO)
    laps: list[int] = []

    def provider():
        laps.append(1)
        if len(laps) == 1:
            raise RuntimeError("llavero")
        return f"keyring{len(laps)}"

    sim = _up_to_date_sim()
    await _run(sim, 3, keyring_provider=provider)
    assert len(laps) == 3
    assert sim.keyrings == ["keyring2", "keyring3"]
    assert "backup.nightly_loop_error (RuntimeError)" in caplog.text


def test_memory_is_null_before_the_first_lap():
    assert NightlyResultMemory().last_result is None


async def test_a_failed_lap_is_remembered_with_only_the_class_of_each_error():
    memory = NightlyResultMemory()
    outcome = BackupPassOutcome(
        BackupPassStatus.FAILED,
        error=ConnectionError("/data/instance/secreto"),
        attempt_mark_error=FileNotFoundError("/data/marca"),
        retention_error=PermissionError("/data/backups/uno"),
        partial_sweep_error=OSError("/data/backups/dos"),
    )
    await _run(_up_to_date_sim(outcomes=[outcome]), 1, memory=memory)
    result = memory.last_result
    assert result is not None
    assert result["status"] == "failed"
    assert result["error"] == "ConnectionError"
    assert result["attempt_mark_error"] == "FileNotFoundError"
    assert result["retention_error"] == "PermissionError"
    assert result["partial_sweep_error"] == "OSError"
    assert "/data/" not in str(result) and "secreto" not in str(result)


async def test_a_good_lap_is_remembered_as_done():
    memory = NightlyResultMemory()
    await _run(_up_to_date_sim(outcomes=[BackupPassOutcome(BackupPassStatus.DONE)]), 1, memory=memory)
    assert memory.last_result is not None
    assert memory.last_result["status"] == "done"
    assert memory.last_result["error"] is None


async def test_an_exception_in_the_pass_is_remembered_as_failed_by_class_only():
    memory = NightlyResultMemory()
    await _run(_up_to_date_sim(outcomes=[RuntimeError("/data/secreto")]), 1, memory=memory)
    assert memory.last_result is not None
    assert memory.last_result["status"] == "failed"
    assert memory.last_result["error"] == "RuntimeError"
    assert "secreto" not in str(memory.last_result)


async def test_a_lock_busy_skip_does_not_erase_an_earlier_failure():
    memory = NightlyResultMemory()
    sim = _up_to_date_sim(
        outcomes=[
            BackupPassOutcome(BackupPassStatus.FAILED, error=ValueError("x")),
            BackupPassOutcome(BackupPassStatus.SKIPPED_LOCK_BUSY),
        ]
    )
    await _run(sim, 2, memory=memory)
    assert sim.events.count("pass") == 2
    assert memory.last_result is not None
    assert memory.last_result["status"] == "failed"


async def test_a_lock_busy_skip_is_remembered_when_there_is_nothing_earlier():
    memory = NightlyResultMemory()
    await _run(_up_to_date_sim(outcomes=[BackupPassOutcome(BackupPassStatus.SKIPPED_LOCK_BUSY)]), 1, memory=memory)
    assert memory.last_result is not None
    assert memory.last_result["status"] == "skipped_lock_busy"


async def test_a_restore_pending_skip_does_replace_an_earlier_result():
    memory = NightlyResultMemory()
    sim = _up_to_date_sim(outcomes=[_DONE, BackupPassOutcome(BackupPassStatus.SKIPPED_RESTORE_PENDING)])
    await _run(sim, 2, memory=memory)
    assert memory.last_result is not None
    assert memory.last_result["status"] == BackupPassStatus.SKIPPED_RESTORE_PENDING.value


async def test_an_unreadable_volume_skip_does_replace_an_earlier_result():
    memory = NightlyResultMemory()
    sim = _up_to_date_sim(outcomes=[_DONE, BackupPassOutcome(BackupPassStatus.SKIPPED_RESTORE_UNVERIFIABLE)])
    await _run(sim, 2, memory=memory)
    assert memory.last_result is not None
    assert memory.last_result["status"] == "skipped_restore_unverifiable"


def test_backup_instant_reads_the_utc_directory_name():
    assert backup_instant(Path("20250610T013000Z")) == datetime(2025, 6, 10, 1, 30, tzinfo=UTC)
    assert backup_instant(Path("manifest.json")) is None
