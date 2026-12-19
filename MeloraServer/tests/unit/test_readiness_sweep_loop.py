"""Bucle del barrido de readiness: cadencia y tolerancia a fallos, sin base de datos."""

from __future__ import annotations

import asyncio

from melora.worker.readiness_sweep import run_readiness_sweep_loop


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
