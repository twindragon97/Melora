"""El turno del runner de loved (M22b S7-3a): lock 13, orden fase A -> fase B y el bucle."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import pytest

from melora.lastfm import loved_sync_runner as module
from melora.lastfm.loved_sync_runner import (
    LovedSyncRunner,
    LovedSyncRunnerSettings,
    LovedTurnResult,
    run_forever,
)

DATABASE_NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


class _LockConnection:
    async def scalar(self, _statement: object) -> datetime:
        return DATABASE_NOW


@pytest.fixture
def lock_held(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    state = {"held": True}

    @asynccontextmanager
    async def fake_lock(engine: object) -> AsyncIterator[object | None]:
        yield _LockConnection() if state["held"] else None

    monkeypatch.setattr(module, "try_hold_loved_sync_runner_lock", fake_lock)
    return state


def _runner(
    monkeypatch: pytest.MonkeyPatch, *, phase_a_result: bool, calls: list[Any], db_now: Any = None
) -> LovedSyncRunner:
    runner = LovedSyncRunner(
        db_now=db_now,
        engine=object(),  # type: ignore[arg-type]
        item_store=object(),  # type: ignore[arg-type]
        like_writer=object(),  # type: ignore[arg-type]
        notify=lambda _user_id: asyncio.sleep(0),
        settings=LovedSyncRunnerSettings(),
    )

    async def phase_a(seeded_before: datetime, result: LovedTurnResult) -> bool:
        calls.append(("a", seeded_before))
        return phase_a_result

    async def phase_b(result: LovedTurnResult, db_now: Any) -> None:
        calls.append(("b", await db_now()))

    monkeypatch.setattr(runner, "run_phase_a", phase_a)
    monkeypatch.setattr(runner, "run_phase_b", phase_b)
    return runner


async def test_sin_la_clave_el_turno_se_salta_y_no_corre_ninguna_fase(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    lock_held["held"] = False
    calls: list[Any] = []
    runner = _runner(monkeypatch, phase_a_result=True, calls=calls)

    result = await runner.run_turn()

    assert result.lock_skipped is True
    assert calls == []


async def test_con_la_clave_corre_la_fase_a_con_la_hora_de_base_y_luego_la_b(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    calls: list[Any] = []
    runner = _runner(monkeypatch, phase_a_result=True, calls=calls)

    result = await runner.run_turn()

    assert result.lock_skipped is False
    # La fase B lee la hora de la base a través de la conexión del lock.
    assert calls == [("a", DATABASE_NOW), ("b", DATABASE_NOW)]


async def test_la_fase_b_recibe_el_db_now_inyectado_si_existe(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    calls: list[Any] = []
    injected_now = datetime(2030, 1, 1, tzinfo=UTC)

    async def injected() -> datetime:
        return injected_now

    runner = _runner(monkeypatch, phase_a_result=True, calls=calls, db_now=injected)

    await runner.run_turn()

    assert calls == [("a", DATABASE_NOW), ("b", injected_now)]


async def test_si_la_fase_a_pide_saltarse_la_b_no_corre(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    calls: list[Any] = []
    runner = _runner(monkeypatch, phase_a_result=False, calls=calls)

    await runner.run_turn()

    assert [name for name, _ in calls] == ["a"]


async def test_el_bucle_sobrevive_a_un_turno_que_falla_y_duerme_el_intervalo() -> None:
    turns = 0
    sleeps: list[float] = []

    class _Runner:
        async def run_turn(self) -> None:
            nonlocal turns
            turns += 1
            if turns == 1:
                raise RuntimeError("fallo del turno")

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        await asyncio.sleep(0)

    task = asyncio.create_task(
        run_forever(_Runner(), LovedSyncRunnerSettings(interval_seconds=7), record_sleep)  # type: ignore[arg-type]
    )
    try:
        while turns < 3:
            await asyncio.sleep(0)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert turns >= 3
    assert sleeps[:2] == [7, 7]


async def test_cancelled_error_saca_al_bucle_sin_tragarselo() -> None:
    class _Runner:
        async def run_turn(self) -> None:
            raise asyncio.CancelledError

    async def no_sleep(_seconds: float) -> None:
        raise AssertionError("no debe dormir tras la cancelación")

    with pytest.raises(asyncio.CancelledError):
        await run_forever(_Runner(), LovedSyncRunnerSettings(), no_sleep)  # type: ignore[arg-type]
