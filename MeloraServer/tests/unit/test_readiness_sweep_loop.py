"""Bucle del barrido de readiness: cadencia y tolerancia a fallos, sin base de datos."""

from __future__ import annotations

import asyncio
import contextlib
import uuid

import pytest
from sqlalchemy.exc import DBAPIError, IntegrityError

from melora.worker.readiness_sweep import ReadinessSweep, run_readiness_sweep_loop


async def test_con_el_lote_lleno_repite_sin_esperar_y_vacio_espera() -> None:
    stop = asyncio.Event()
    answers = [True, True, False]
    calls = 0

    async def run_pass() -> bool:
        nonlocal calls
        calls += 1
        if calls == len(answers):
            stop.set()
        return answers[calls - 1]

    # Con un intervalo enorme, sólo termina si las pasadas con lote lleno no esperan.
    await asyncio.wait_for(run_readiness_sweep_loop(stop, run_pass=run_pass, interval_seconds=3600), 5)

    assert calls == 3


class _FakeConnection:
    def __init__(self, engine: _FakeEngine) -> None:
        self._engine = engine

    async def execute(self, statement, params=None):
        sql = str(statement)
        self._engine.statements.append(sql)
        if "INSERT INTO personalization_readiness" in sql and self._engine.ensure_error is not None:
            raise self._engine.ensure_error
        if "SELECT user_id" in sql:
            return [(user_id,) for user_id in self._engine.due]
        return []


class _FakeEngine:
    def __init__(self, *, due=(), ensure_error: Exception | None = None) -> None:
        self.due = list(due)
        self.ensure_error = ensure_error
        self.statements: list[str] = []

    @contextlib.asynccontextmanager
    async def begin(self):
        yield _FakeConnection(self)


class _AccountGoneDriverError(Exception):
    sqlstate = "23503"
    constraint_name = "personalization_readiness_user_id_fkey"


class _OtherDriverError(Exception):
    sqlstate = "23503"
    constraint_name = "track_artist_id_fkey"


class _CountingEvaluator:
    def __init__(self) -> None:
        self.seen: list[uuid.UUID] = []

    async def evaluate_if_due(self, user_id, now, **kwargs):
        self.seen.append(user_id)


async def test_una_cuenta_borrada_al_crear_filas_no_impide_evaluar_al_resto() -> None:
    user_id = uuid.uuid4()
    error = IntegrityError("INSERT", {}, _AccountGoneDriverError())
    evaluator = _CountingEvaluator()
    sweep = ReadinessSweep(_FakeEngine(due=[user_id], ensure_error=error), evaluator, batch=5)  # type: ignore[arg-type]

    await sweep.run_pass()

    assert evaluator.seen == [user_id]


async def test_otra_violacion_de_clave_foranea_sigue_subiendo() -> None:
    error = IntegrityError("INSERT", {}, _OtherDriverError())
    sweep = ReadinessSweep(_FakeEngine(ensure_error=error), _CountingEvaluator(), batch=5)  # type: ignore[arg-type]

    with pytest.raises(IntegrityError):
        await sweep.run_pass()


async def test_un_lote_de_fallos_no_pide_repetir_sin_esperar_y_aplaza_a_cada_uno() -> None:
    class AlwaysFails:
        async def evaluate_if_due(self, user_id, now, **kwargs):
            raise RuntimeError("roto")

    engine = _FakeEngine(due=[uuid.uuid4(), uuid.uuid4()])
    sweep = ReadinessSweep(engine, AlwaysFails(), batch=2)  # type: ignore[arg-type]

    batch_was_full = await sweep.run_pass()

    assert batch_was_full is False
    assert sum("UPDATE personalization_readiness" in sql for sql in engine.statements) == 2


async def test_un_cerrojo_ocupado_no_aplaza_al_usuario_ni_corta_la_pasada() -> None:
    from melora.platform.errors import PersonalizationLockTimeoutError

    busy, fine = uuid.uuid4(), uuid.uuid4()
    seen: list[uuid.UUID] = []

    class FirstIsBusy:
        async def evaluate_if_due(self, user_id, now, **kwargs):
            seen.append(user_id)
            if user_id == busy:
                raise PersonalizationLockTimeoutError("busy")

    engine = _FakeEngine(due=[busy, fine])
    sweep = ReadinessSweep(engine, FirstIsBusy(), batch=2)  # type: ignore[arg-type]

    batch_was_full = await sweep.run_pass()

    assert seen == [busy, fine]
    # Lote entero de vencidos y uno evaluado: los de detrás siguen en cabeza, no se espera 60 s.
    assert batch_was_full is True
    # Sin aplazo: el «evaluar ya» de quien lo adelantó se conserva.
    assert not any("UPDATE personalization_readiness" in sql for sql in engine.statements)


async def test_un_lote_entero_de_cerrojos_ocupados_no_pide_repetir_sin_esperar() -> None:
    from melora.platform.errors import PersonalizationLockTimeoutError

    class AllBusy:
        async def evaluate_if_due(self, user_id, now, **kwargs):
            raise PersonalizationLockTimeoutError("busy")

    sweep = ReadinessSweep(_FakeEngine(due=[uuid.uuid4(), uuid.uuid4()]), AllBusy(), batch=2)  # type: ignore[arg-type]

    assert await sweep.run_pass() is False


async def test_un_lote_a_medias_no_pide_repetir_sin_esperar() -> None:
    sweep = ReadinessSweep(_FakeEngine(due=[uuid.uuid4()]), _CountingEvaluator(), batch=2)  # type: ignore[arg-type]

    assert await sweep.run_pass() is False


class _DeadlockDriverError(Exception):
    sqlstate = "40P01"


class _OtherDriverFailure(Exception):
    sqlstate = "57014"


async def test_un_interbloqueo_se_trata_como_cerrojo_ocupado_y_no_aplaza() -> None:
    deadlocked, fine = uuid.uuid4(), uuid.uuid4()
    seen: list[uuid.UUID] = []

    class FirstDeadlocks:
        async def evaluate_if_due(self, user_id, now, **kwargs):
            seen.append(user_id)
            if user_id == deadlocked:
                raise DBAPIError("SELECT", {}, _DeadlockDriverError())

    engine = _FakeEngine(due=[deadlocked, fine])
    sweep = ReadinessSweep(engine, FirstDeadlocks(), batch=2)  # type: ignore[arg-type]

    await sweep.run_pass()

    assert seen == [deadlocked, fine]
    assert not any("UPDATE personalization_readiness" in sql for sql in engine.statements)


async def test_otro_error_de_base_de_datos_sigue_aplazando_al_usuario() -> None:
    class FailsWithOtherSqlstate:
        async def evaluate_if_due(self, user_id, now, **kwargs):
            raise DBAPIError("SELECT", {}, _OtherDriverFailure())

    engine = _FakeEngine(due=[uuid.uuid4()])
    sweep = ReadinessSweep(engine, FailsWithOtherSqlstate(), batch=2)  # type: ignore[arg-type]

    await sweep.run_pass()

    assert sum("UPDATE personalization_readiness" in sql for sql in engine.statements) == 1


async def test_una_pasada_rota_no_tumba_el_bucle() -> None:
    stop = asyncio.Event()
    calls = 0

    async def run_pass() -> bool:
        nonlocal calls
        calls += 1
        if calls == 2:
            stop.set()
            return False
        raise RuntimeError("fallo")

    await asyncio.wait_for(run_readiness_sweep_loop(stop, run_pass=run_pass, interval_seconds=0.01), 5)

    assert calls == 2
