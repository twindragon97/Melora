"""M22b S7-3b: el runner de loved arranca y se para con el `lifespan` del `api`, y sólo si está activado."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI

from melora.interfaces.http.app import _close_services_on_shutdown, _start_loved_sync_runner
from melora.lastfm.loved_sync_runner import LovedSyncRunnerSettings
from melora.platform.config import LOVED_SYNC_RUNNER_ENABLED_ENV, load_loved_sync_runner_settings

_TASK_NAME = "loved-sync-runner"


class _FakeRunner:
    def __init__(self) -> None:
        self.turns = 0
        self.turn_started = asyncio.Event()

    async def run_turn(self) -> None:
        self.turns += 1
        self.turn_started.set()


def _app_with(runner: object | None, settings: LovedSyncRunnerSettings | None) -> FastAPI:
    app = FastAPI()
    if runner is not None:
        app.state.loved_sync_runner = runner
    if settings is not None:
        app.state.loved_sync_runner_settings = settings
    return app


def _running() -> list[asyncio.Task[object]]:
    return [task for task in asyncio.all_tasks() if task.get_name() == _TASK_NAME]


async def test_arranca_con_los_ajustes_y_se_espera_al_apagar() -> None:
    runner = _FakeRunner()
    app = _app_with(runner, LovedSyncRunnerSettings(enabled=True, interval_seconds=1))

    async with _close_services_on_shutdown(app):
        await asyncio.wait_for(runner.turn_started.wait(), timeout=2)
        running = _running()
        assert len(running) == 1

    assert running[0].done()
    assert not _running()


async def test_con_enabled_false_no_arranca() -> None:
    runner = _FakeRunner()
    app = _app_with(runner, LovedSyncRunnerSettings(enabled=False))

    assert _start_loved_sync_runner(app) is None
    assert runner.turns == 0


@pytest.mark.parametrize("missing", ["runner", "settings"])
async def test_si_falta_el_runner_o_los_ajustes_no_arranca(missing: str) -> None:
    runner = None if missing == "runner" else _FakeRunner()
    settings = None if missing == "settings" else LovedSyncRunnerSettings()

    assert _start_loved_sync_runner(_app_with(runner, settings)) is None


def test_los_ajustes_por_defecto_son_los_de_la_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(LOVED_SYNC_RUNNER_ENABLED_ENV, raising=False)

    settings = load_loved_sync_runner_settings()

    assert settings == LovedSyncRunnerSettings(
        interval_seconds=30,
        resolutions_per_turn=20,
        resolve_timeout_seconds=60,
        resolution_step_budget_seconds=120,
        spacing_retry_max=1,
        enabled=True,
    )


def test_la_variable_de_entorno_lo_desactiva(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LOVED_SYNC_RUNNER_ENABLED_ENV, "false")

    assert load_loved_sync_runner_settings().enabled is False
