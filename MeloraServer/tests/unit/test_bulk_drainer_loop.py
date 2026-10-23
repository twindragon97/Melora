"""El bucle del drenador y su ciclo de vida en el lifespan (M14 S5c)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi import FastAPI

from melora.acquisition.bulk_drainer import BulkDrainer, BulkDrainSettings, run_forever
from melora.interfaces.http.app import _close_services_on_shutdown


class _FakeDrainer:
    def __init__(self, *, fail_first: bool = False) -> None:
        self.turns = 0
        self.fail_first = fail_first
        self.cancelled = False
        self.turn_started = asyncio.Event()
        self.wake_requested = asyncio.Event()

    async def wait_for_wake(self, timeout_seconds: float) -> None:
        try:
            await asyncio.wait_for(self.wake_requested.wait(), timeout_seconds)
        except asyncio.TimeoutError:
            pass
        self.wake_requested.clear()

    async def run_turn(self) -> None:
        self.turns += 1
        self.turn_started.set()
        if self.fail_first and self.turns == 1:
            raise RuntimeError("fallo transitorio")


async def _instant_sleep(_seconds: float) -> None:
    await asyncio.sleep(0)


async def test_el_bucle_llama_a_run_turn_repetidamente() -> None:
    drainer = _FakeDrainer()
    task = asyncio.create_task(run_forever(drainer, BulkDrainSettings(), _instant_sleep))  # type: ignore[arg-type]

    while drainer.turns < 3:
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert drainer.turns >= 3


async def test_un_turno_que_falla_no_para_el_bucle(caplog: pytest.LogCaptureFixture) -> None:
    drainer = _FakeDrainer(fail_first=True)
    task = asyncio.create_task(run_forever(drainer, BulkDrainSettings(), _instant_sleep))  # type: ignore[arg-type]

    while drainer.turns < 2:
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert drainer.turns >= 2
    assert any("Falló un turno" in record.message for record in caplog.records)


async def test_la_cancelacion_se_propaga_y_la_tarea_termina() -> None:
    drainer = _FakeDrainer()
    sleeping = asyncio.Event()

    async def blocking_sleep(_seconds: float) -> None:
        sleeping.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(run_forever(drainer, BulkDrainSettings(), blocking_sleep))  # type: ignore[arg-type]
    await sleeping.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert task.done() and task.cancelled()


def _app_with(drainer: Any, settings: BulkDrainSettings) -> FastAPI:
    app = FastAPI()
    app.state.bulk_drainer = drainer
    app.state.bulk_drain_settings = settings
    return app


async def test_con_enabled_false_no_se_arranca_ninguna_tarea() -> None:
    drainer = _FakeDrainer()
    app = _app_with(drainer, BulkDrainSettings(enabled=False, interval_seconds=1))
    before = set(asyncio.all_tasks())

    async with _close_services_on_shutdown(app):
        await asyncio.sleep(0.05)
        assert set(asyncio.all_tasks()) == before

    assert drainer.turns == 0


async def test_el_lifespan_arranca_el_bucle_y_lo_espera_al_apagar() -> None:
    drainer = _FakeDrainer()
    app = _app_with(drainer, BulkDrainSettings(enabled=True, interval_seconds=1))

    async with _close_services_on_shutdown(app):
        await asyncio.wait_for(drainer.turn_started.wait(), timeout=2)
        running = [t for t in asyncio.all_tasks() if t.get_name() == "bulk-drainer"]
        assert len(running) == 1

    # Al salir del lifespan la tarea ya terminó: se esperó, no sólo se canceló.
    assert running[0].done()
    assert not [t for t in asyncio.all_tasks() if t.get_name() == "bulk-drainer"]


async def test_wake_adelanta_el_turno_sin_esperar_al_intervalo() -> None:
    drainer = BulkDrainer.__new__(BulkDrainer)
    drainer._wake_requested = asyncio.Event()  # type: ignore[attr-defined]
    turns = 0
    second_turn = asyncio.Event()

    async def run_turn() -> None:
        nonlocal turns
        turns += 1
        if turns == 2:
            second_turn.set()

    drainer.run_turn = run_turn  # type: ignore[method-assign]
    task = asyncio.create_task(run_forever(drainer, BulkDrainSettings(interval_seconds=3600)))
    while turns < 1:
        await asyncio.sleep(0)
    await asyncio.sleep(0.01)
    assert turns == 1  # esperando el intervalo de una hora

    drainer.wake()
    await asyncio.wait_for(second_turn.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert turns >= 2


async def test_wake_durante_un_turno_se_conserva_para_el_siguiente() -> None:
    drainer = BulkDrainer.__new__(BulkDrainer)
    drainer._wake_requested = asyncio.Event()  # type: ignore[attr-defined]
    drainer.wake()

    await asyncio.wait_for(drainer.wait_for_wake(3600), timeout=2)

    assert not drainer._wake_requested.is_set()  # type: ignore[attr-defined]
