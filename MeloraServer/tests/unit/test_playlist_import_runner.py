"""`PlaylistImportRunner` (M20 S5a), sin base real.

La clave 12, el SQL de `playlist_import_store` y `ResolutionService.resolve_queued` se sustituyen
por dobles que anotan las llamadas. Que el SQL y `resolve_queued` hagan lo que dicen se prueba
contra PostgreSQL en `tests/integration/test_playlist_import_runner_smoke.py`.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from melora.library import playlist_import_runner as module
from melora.library.playlist_import_runner import (
    PlaylistImportRunner,
    PlaylistImportRunnerSettings,
    run_forever,
)
from melora.library.playlist_import_store import DueResolution
from melora.matching.models import ResolutionState
from melora.matching.service import QueuedOutcome
from melora.platform.errors import DatabaseUnavailableError

NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)
USER_A, USER_B = uuid.UUID(int=1), uuid.UUID(int=2)
#: Plazo de lectura por defecto (300 s) más el margen de 60 s.
CUTOFF = NOW - timedelta(seconds=360)


class _Begin:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *args: object) -> bool:
        return False


class _Engine:
    def begin(self) -> _Begin:
        return _Begin()


class _LockConnection:
    async def scalar(self, statement: object, params: object = None) -> datetime:
        return NOW


class _Clock:
    """Reloj falso: `sleep` lo adelanta, así que el ritmo se mide sin esperar."""

    def __init__(self) -> None:
        self.now = NOW
        self.sleeps: list[float] = []

    def __call__(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += timedelta(seconds=seconds)


class _Resolution:
    def __init__(self, outcomes: dict[uuid.UUID, Any] | None = None) -> None:
        self.calls: list[uuid.UUID] = []
        self.outcomes = outcomes or {}

    async def resolve_queued(self, resolution_id: uuid.UUID, *, cap: int, artwork_store: object):
        self.calls.append(resolution_id)
        outcome = self.outcomes.get(resolution_id, QueuedOutcome(state=ResolutionState.RESOLVED_AUTO))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _Imports:
    def __init__(self) -> None:
        self.read: list[uuid.UUID] = []
        self.timeouts: list[float | None] = []

    async def run_reading(self, import_id: uuid.UUID, *, timeout_seconds: float | None = None) -> str:
        self.read.append(import_id)
        self.timeouts.append(timeout_seconds)
        return "resolving"


class _Store:
    def __init__(self) -> None:
        self.interrupts: list[datetime] = []
        self.reading: list[uuid.UUID] = []
        self.due: list[DueResolution] = []
        self.calls: list[tuple[str, datetime]] = []
        self.parked: list[tuple[uuid.UUID, str]] = []

    async def interrupt_stale_readings(self, connection: object, cutoff: datetime) -> int:
        self.interrupts.append(cutoff)
        return 2

    async def list_reading_import_ids(self, connection: object) -> list[uuid.UUID]:
        return list(self.reading)

    async def list_due_resolutions(self, connection: object, **kwargs: Any) -> list[DueResolution]:
        return list(self.due)

    async def expire_stale_transient(self, connection: object, give_up_before: datetime) -> int:
        self.calls.append(("expire", give_up_before))
        return 0

    async def finish_idle_imports(self, connection: object) -> int:
        self.calls.append(("finish", NOW))
        return 1

    async def purge_old_imports(self, connection: object, cutoff: datetime) -> int:
        self.calls.append(("purge", cutoff))
        return 0

    async def park_resolution_as_transient(
        self, connection: object, resolution_id: uuid.UUID, failure_kind: str
    ) -> None:
        self.parked.append((resolution_id, failure_kind))

    DueResolution = DueResolution


@pytest.fixture
def lock_held(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    state = {"held": True}

    @asynccontextmanager
    async def fake_lock(engine: object) -> AsyncIterator[object | None]:
        yield _LockConnection() if state["held"] else None

    monkeypatch.setattr(module, "try_hold_playlist_import_runner_lock", fake_lock)

    async def not_at_cap(connection: object, user_id: uuid.UUID, now: datetime) -> int:
        return 0

    monkeypatch.setattr(module, "count_search_result_downloads", not_at_cap)
    return state


def _runner(
    store: _Store,
    resolution: _Resolution,
    clock: _Clock,
    monkeypatch: pytest.MonkeyPatch,
    *,
    imports: _Imports | None = None,
    cap: int = 10,
) -> PlaylistImportRunner:
    monkeypatch.setattr(module, "store", store)
    return PlaylistImportRunner(
        engine=_Engine(),  # type: ignore[arg-type]
        imports=imports or _Imports(),  # type: ignore[arg-type]
        resolution=resolution,  # type: ignore[arg-type]
        settings=PlaylistImportRunnerSettings(),
        clock=clock,
        search_result_daily_cap=cap,
        sleep=clock.sleep,
    )


def _due(*pairs: tuple[uuid.UUID, int]) -> list[DueResolution]:
    return [DueResolution(resolution_id=uuid.UUID(int=100 + n), user_id=user) for user, n in pairs]


async def test_los_usuarios_se_alternan_aunque_uno_tenga_muchos(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.due = _due((USER_A, 1), (USER_A, 2), (USER_A, 3), (USER_B, 4), (USER_B, 5))
    resolution = _Resolution()
    runner = _runner(store, resolution, _Clock(), monkeypatch)

    result = await runner.run_turn()

    owners = {item.resolution_id: item.user_id for item in store.due}
    assert [owners[call] for call in resolution.calls] == [USER_A, USER_B, USER_A, USER_B, USER_A]
    assert result.resolved == 5


async def test_el_siguiente_turno_empieza_por_el_usuario_que_sigue_al_ultimo_servido(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.due = _due((USER_A, 1), (USER_B, 2))
    resolution = _Resolution()
    runner = _runner(store, resolution, _Clock(), monkeypatch)
    await runner.run_turn()
    resolution.calls.clear()

    await runner.run_turn()

    # Servidos A, B: ahora toca A después de B... y el último fue B, así que arranca A.
    assert resolution.calls[0] == store.due[0].resolution_id


async def test_el_ritmo_es_de_una_por_segundo_con_reloj_falso(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.due = _due((USER_A, 1), (USER_B, 2), (USER_A, 3))
    clock = _Clock()
    runner = _runner(store, _Resolution(), clock, monkeypatch)

    await runner.run_turn()

    assert clock.sleeps == [1, 1]  # la primera no espera; las otras dos sí
    assert clock.now - NOW == timedelta(seconds=2)


async def test_los_resultados_se_cuentan_por_tipo(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.due = _due((USER_A, 1), (USER_A, 2), (USER_A, 3), (USER_A, 4))
    ids = [item.resolution_id for item in store.due]
    resolution = _Resolution(
        {
            ids[0]: QueuedOutcome(state=ResolutionState.RESOLVED_AUTO, reused=True),
            ids[1]: QueuedOutcome(state=ResolutionState.NEEDS_CHOICE),
            ids[2]: QueuedOutcome(state=ResolutionState.TRANSIENT_FAILURE),
            ids[3]: QueuedOutcome(state=ResolutionState.NO_CANDIDATES),
        }
    )
    runner = _runner(store, resolution, _Clock(), monkeypatch)

    result = await runner.run_turn()

    assert (result.reused, result.needs_choice, result.transient, result.not_found) == (1, 1, 1, 1)
    assert result.resolved == 0


async def test_un_expediente_que_falla_no_para_el_turno(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool], caplog: pytest.LogCaptureFixture
) -> None:
    store = _Store()
    store.due = _due((USER_A, 1), (USER_B, 2))
    resolution = _Resolution({store.due[0].resolution_id: DatabaseUnavailableError("x")})
    runner = _runner(store, resolution, _Clock(), monkeypatch)

    result = await runner.run_turn()

    assert result.errors == 1 and result.resolved == 1
    assert len(resolution.calls) == 2


async def test_un_expediente_con_una_excepcion_inesperada_no_bloquea_y_queda_apartado(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.due = _due((USER_A, 1), (USER_B, 2))
    resolution = _Resolution({store.due[0].resolution_id: TypeError("target_artists")})
    runner = _runner(store, resolution, _Clock(), monkeypatch)

    result = await runner.run_turn()

    assert result.errors == 1 and result.resolved == 1
    assert store.parked == [(store.due[0].resolution_id, "TypeError")]
    assert ("finish", NOW) in store.calls  # el cierre sigue corriendo


async def test_el_cierre_corre_aunque_la_ronda_de_resolucion_reviente(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    runner = _runner(store, _Resolution(), _Clock(), monkeypatch)

    async def boom(*args: object) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(runner, "_resolve_round", boom)

    with pytest.raises(RuntimeError):
        await runner.run_turn()

    assert ("finish", NOW) in store.calls


async def test_la_lectura_recibe_el_plazo_total_de_los_ajustes(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.reading = [uuid.UUID(int=7)]
    imports = _Imports()
    runner = _runner(store, _Resolution(), _Clock(), monkeypatch, imports=imports)

    await runner.run_turn()

    assert imports.timeouts == [PlaylistImportRunnerSettings().read_timeout_seconds]


async def test_un_429_deja_de_llamar_al_proveedor_el_resto_del_turno(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.due = _due((USER_A, 1), (USER_B, 2), (USER_A, 3))
    resolution = _Resolution(
        {store.due[0].resolution_id: QueuedOutcome(state=ResolutionState.TRANSIENT_FAILURE, rate_limited=True)}
    )
    runner = _runner(store, resolution, _Clock(), monkeypatch)

    result = await runner.run_turn()

    assert len(resolution.calls) == 1
    assert result.provider_halted is True


async def test_la_reading_se_lee_y_la_interrumpida_se_marca_solo_una_vez(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.reading = [uuid.UUID(int=7)]
    imports = _Imports()
    runner = _runner(store, _Resolution(), _Clock(), monkeypatch, imports=imports)

    lock_held["held"] = False
    skipped = await runner.run_turn()
    lock_held["held"] = True
    first = await runner.run_turn()
    second = await runner.run_turn()

    assert skipped.lock_skipped and store.interrupts == [CUTOFF]  # el turno sin clave no gastó la marca
    assert first.interrupted == 2 and second.interrupted == 0
    assert imports.read == [uuid.UUID(int=7), uuid.UUID(int=7)]


async def test_tope_diario_salta_al_usuario_y_expone_paused_until(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.due = _due((USER_A, 1), (USER_B, 2))
    wake = NOW + timedelta(hours=5)

    async def used(connection: object, user_id: uuid.UUID, now: datetime) -> int:
        return 10 if user_id == USER_A else 0

    async def slot(connection: object, user_id: uuid.UUID, now: datetime) -> datetime:
        return wake

    monkeypatch.setattr(module, "count_search_result_downloads", used)
    monkeypatch.setattr(module, "next_search_result_slot_at", slot)
    resolution = _Resolution()
    runner = _runner(store, resolution, _Clock(), monkeypatch, cap=10)

    result = await runner.run_turn()

    assert resolution.calls == [store.due[1].resolution_id]
    assert result.paused_users == 1
    assert runner.paused_until(USER_A) == wake
    assert runner.paused_until(USER_B) is None


async def test_cuando_el_tope_se_agota_dentro_de_la_transaccion_se_salta_al_usuario(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    store.due = _due((USER_A, 1), (USER_A, 2))
    resolution = _Resolution({store.due[0].resolution_id: QueuedOutcome(state=ResolutionState.QUEUED, daily_cap=True)})
    runner = _runner(store, resolution, _Clock(), monkeypatch)

    await runner.run_turn()

    assert len(resolution.calls) == 1
    assert runner.paused_until(USER_A) is not None


async def test_la_retencion_purga_a_los_30_dias_y_cierra_lo_que_no_tiene_pendientes(
    monkeypatch: pytest.MonkeyPatch, lock_held: dict[str, bool]
) -> None:
    store = _Store()
    runner = _runner(store, _Resolution(), _Clock(), monkeypatch)

    result = await runner.run_turn()

    assert ("purge", NOW - timedelta(days=30)) in store.calls
    assert ("expire", NOW - timedelta(hours=6)) in store.calls
    assert result.finished == 1


async def test_el_bucle_llama_a_run_turn_y_un_turno_que_falla_no_lo_para() -> None:
    turns = 0

    class _Runner:
        async def run_turn(self) -> None:
            nonlocal turns
            turns += 1
            if turns == 1:
                raise RuntimeError("fallo transitorio")

    async def instant_sleep(_seconds: float) -> None:
        await asyncio.sleep(0)

    task = asyncio.create_task(
        run_forever(_Runner(), PlaylistImportRunnerSettings(), instant_sleep)  # type: ignore[arg-type]
    )
    try:
        while turns < 3:
            await asyncio.sleep(0)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert turns >= 3
