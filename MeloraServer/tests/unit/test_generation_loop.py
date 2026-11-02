"""El bucle de generación (M23b S12f): encadena, duerme, sobrevive a un turno roto y barre cada ronda."""

from __future__ import annotations

import asyncio

from melora.worker.generation_loop import run_generation_loop


class Script:
    """Turnos guionizados; al agotarse el guion pide el apagado."""

    def __init__(self, stop: asyncio.Event, turns: list[bool | Exception]) -> None:
        self.stop = stop
        self.turns = list(turns)
        self.calls: list[str] = []

    async def run_turn(self) -> bool:
        self.calls.append("turn")
        if not self.turns:
            self.stop.set()
            return False
        step = self.turns.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    async def bootstrap(self) -> int:
        self.calls.append("bootstrap")
        return 0

    async def promote(self) -> int:
        self.calls.append("promote")
        return 0

    async def pause(self, stop_event: asyncio.Event, seconds: float) -> None:
        self.calls.append(f"pause{seconds:g}")


async def run(turns: list[bool | Exception]) -> list[str]:
    stop = asyncio.Event()
    script = Script(stop, turns)
    await run_generation_loop(
        stop,
        run_turn=script.run_turn,
        bootstrap=script.bootstrap,
        promote=script.promote,
        idle_seconds=7,
        pause=script.pause,
    )
    return script.calls


async def test_encadena_mientras_devuelve_true_y_duerme_con_false() -> None:
    calls = await run([True, True, False])

    assert calls[:6] == ["bootstrap", "promote", "turn", "turn", "turn", "pause7"]


async def test_una_excepcion_de_turno_no_tumba_el_bucle() -> None:
    calls = await run([RuntimeError("boom"), True])

    assert calls[:7] == ["bootstrap", "promote", "turn", "pause7", "bootstrap", "promote", "turn"]
    assert calls.count("turn") >= 3  # siguió después del fallo hasta agotar el guion


async def test_un_barrido_roto_no_impide_los_turnos() -> None:
    stop = asyncio.Event()
    script = Script(stop, [False])

    async def broken() -> int:
        raise RuntimeError("boom")

    await run_generation_loop(
        stop, run_turn=script.run_turn, bootstrap=broken, promote=script.promote, idle_seconds=1, pause=script.pause
    )

    assert script.calls[:2] == ["promote", "turn"]


async def test_barre_al_inicio_de_cada_ronda_no_en_cada_turno() -> None:
    calls = await run([True, True, False, False])

    assert calls[:5] == ["bootstrap", "promote", "turn", "turn", "turn"]
