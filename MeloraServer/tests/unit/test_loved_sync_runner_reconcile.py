"""La reconciliación de likes dentro del turno del runner de loved: cuándo corre, cuándo consume la marca y qué registra."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest

from melora.lastfm import gate_store
from melora.lastfm import loved_sync_runner as module
from melora.lastfm.gate import GateState, LastFmGate
from melora.lastfm.love_reconcile import LoveReconcileCounts
from melora.lastfm.loved_sync_runner import LovedSyncRunner, LovedSyncRunnerSettings, LovedTurnResult

DATABASE_NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
MARK = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
NEWER_MARK = MARK + timedelta(minutes=5)
SECRET_ARTIST = "Artista Privado"
SECRET_TRACK = "Pista Privada"


class _LockConnection:
    async def scalar(self, _statement: object) -> datetime:
        return DATABASE_NOW


@pytest.fixture(autouse=True)
def lock_held(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def fake_lock(engine: object) -> AsyncIterator[object | None]:
        yield _LockConnection()

    monkeypatch.setattr(module, "try_hold_loved_sync_runner_lock", fake_lock)


class _FakeStore:
    """Emula el `WHERE love_reconcile_requested_at = :leida` de la sentencia real."""

    def __init__(self, *, marker: datetime | None, pro_since: datetime | None = None) -> None:
        self.marker = marker
        self.pro_since = pro_since

    async def read_state(self) -> GateState:
        return GateState(
            stop_reason=None,
            rate_limited_until=None,
            consecutive_rate_limits=0,
            pro_required_since=self.pro_since,
            love_reconcile_requested_at=self.marker,
        )

    async def consume_love_reconcile(self, requested_at: datetime) -> bool:
        if self.marker != requested_at:
            return False
        self.marker = None
        return True


class _FakeReconciler:
    def __init__(self, store: _FakeStore, *, marker_during_pass: datetime | None = None) -> None:
        self.calls = 0
        self._store = store
        self._marker_during_pass = marker_during_pass

    async def reconcile(self) -> LoveReconcileCounts:
        self.calls += 1
        if self._marker_during_pass is not None:
            self._store.marker = self._marker_during_pass
        return LoveReconcileCounts(users=2, loves=5, unloves=1)


def _runner(store: _FakeStore, reconciler: _FakeReconciler, monkeypatch: pytest.MonkeyPatch) -> LovedSyncRunner:
    runner = LovedSyncRunner(
        engine=object(),  # type: ignore[arg-type]
        item_store=object(),  # type: ignore[arg-type]
        like_writer=object(),  # type: ignore[arg-type]
        notify=lambda _user_id: asyncio.sleep(0),
        settings=LovedSyncRunnerSettings(),
        gate=LastFmGate(store, base_seconds=1, max_seconds=2),  # type: ignore[arg-type]
        love_reconciler=reconciler,  # type: ignore[arg-type]
    )

    async def phase_a(seeded_before: datetime, result: LovedTurnResult) -> bool:
        return False

    monkeypatch.setattr(runner, "run_phase_a", phase_a)
    return runner


async def test_con_marca_y_lecturas_permitidas_reconcilia_y_consume_la_marca(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _FakeStore(marker=MARK)
    reconciler = _FakeReconciler(store)

    await _runner(store, reconciler, monkeypatch).run_turn()

    assert reconciler.calls == 1
    assert store.marker is None


async def test_con_pro_required_no_reconcilia_y_deja_la_marca(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _FakeStore(marker=MARK, pro_since=MARK)
    reconciler = _FakeReconciler(store)

    await _runner(store, reconciler, monkeypatch).run_turn()

    assert reconciler.calls == 0
    assert store.marker == MARK


async def test_sin_marca_no_reconcilia(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _FakeStore(marker=None)
    reconciler = _FakeReconciler(store)

    await _runner(store, reconciler, monkeypatch).run_turn()

    assert reconciler.calls == 0


async def test_una_peticion_nueva_durante_la_pasada_no_se_pierde(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _FakeStore(marker=MARK)
    reconciler = _FakeReconciler(store, marker_during_pass=NEWER_MARK)

    await _runner(store, reconciler, monkeypatch).run_turn()

    assert store.marker == NEWER_MARK

    # El turno siguiente la ve y repite la pasada.
    reconciler._marker_during_pass = None
    await _runner(store, reconciler, monkeypatch).run_turn()
    assert reconciler.calls == 2
    assert store.marker is None


def test_una_peticion_nueva_durante_la_pasada_no_se_pierde_la_sentencia_solo_casa_con_la_marca_leida() -> None:
    sql = gate_store._CONSUME_LOVE_RECONCILE.text

    assert "love_reconcile_requested_at = :leida" in sql
    assert sql.index("WHERE") < sql.index(":leida")


async def test_el_log_lleva_recuentos_y_no_nombres(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    store = _FakeStore(marker=MARK)
    reconciler = _FakeReconciler(store)

    with caplog.at_level(logging.INFO, logger=module.logger.name):
        await _runner(store, reconciler, monkeypatch).run_turn()

    line = next(record.getMessage() for record in caplog.records if "Reconciliación" in record.getMessage())
    assert "usuarios=2" in line and "loves=5" in line and "unloves=1" in line
    assert SECRET_ARTIST not in caplog.text and SECRET_TRACK not in caplog.text


async def test_un_fallo_de_la_reconciliacion_no_tumba_el_turno_y_deja_la_marca(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    store = _FakeStore(marker=MARK)

    class _Failing:
        async def reconcile(self) -> LoveReconcileCounts:
            raise ValueError(f"{SECRET_ARTIST} - {SECRET_TRACK}")

    runner = _runner(store, _FakeReconciler(store), monkeypatch)
    runner._love_reconciler = _Failing()  # type: ignore[assignment]

    with caplog.at_level(logging.WARNING, logger=module.logger.name):
        result = await runner.run_turn()

    assert result.lock_skipped is False
    assert store.marker == MARK
    assert "ValueError" in caplog.text
    assert SECRET_ARTIST not in caplog.text
