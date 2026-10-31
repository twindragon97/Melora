"""M23a CF4b: el cerrojo del pacer respeta la prioridad (P0-P2 esperan con tope; P3-P5 ceden).

Asyncio real; la sincronización es con eventos y `sleep(0)`, nunca dormir de verdad.
Cada prueba va con `wait_for` para que un bloqueo falle en vez de colgar.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TypeVar

import pytest

from melora.lastfm.pacer import LastFmPacer, PacerSettings, Priority

SETTINGS = PacerSettings()
LIMIT = 5.0
T = TypeVar("T")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeStore:
    async def read_rate(self) -> float:
        return 1.0

    async def record_successes(self, count: int, settings: PacerSettings) -> None:
        return None


def rich_pacer(**kwargs: float) -> LastFmPacer:
    """Pacer con las cubetas llenas, para que la ficha nunca sea el motivo de un rechazo."""
    clock = Clock()
    pacer = LastFmPacer(FakeStore(), SETTINGS, clock, **kwargs)
    clock.now += 10_000.0
    return pacer


async def settle() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


async def bounded(awaitable: Awaitable[T]) -> T:
    return await asyncio.wait_for(awaitable, LIMIT)


async def hold(pacer: LastFmPacer, priority: Priority, started: asyncio.Event, release: asyncio.Event) -> bool:
    async with pacer.permit(priority) as grant:
        started.set()
        await release.wait()
        return bool(grant)


async def ask(pacer: LastFmPacer, priority: Priority) -> bool:
    async with pacer.permit(priority) as grant:
        return bool(grant)


async def test_p0_espera_a_un_p4_en_curso_y_entra_al_soltarse() -> None:
    async def scenario() -> None:
        pacer = rich_pacer()
        started, release = asyncio.Event(), asyncio.Event()
        holder = asyncio.create_task(hold(pacer, Priority.P4, started, release))
        await started.wait()
        waiter = asyncio.create_task(ask(pacer, Priority.P0))
        await settle()
        assert not waiter.done()  # espera, no cede
        release.set()
        assert await waiter is True
        assert await holder is True

    await bounded(scenario())


async def test_un_p4_nuevo_no_se_cuela_con_un_p0_esperando() -> None:
    async def scenario() -> None:
        pacer = rich_pacer()
        waiter: asyncio.Task[bool]
        async with pacer.permit(Priority.P4) as holder:
            assert holder
            waiter = asyncio.create_task(ask(pacer, Priority.P0))
            await settle()
        # El cerrojo acaba de soltarse y el P0 aún no ha despertado: el P4 lo ve libre.
        async with pacer.permit(Priority.P4) as sneaky:
            assert not sneaky
        assert await waiter is True

    await bounded(scenario())


@pytest.mark.parametrize("priority", [Priority.P3, Priority.P4, Priority.P5])
async def test_las_de_fondo_bajas_ceden_al_instante_si_esta_ocupado(priority: Priority) -> None:
    async def scenario() -> None:
        pacer = rich_pacer()
        started, release = asyncio.Event(), asyncio.Event()
        holder = asyncio.create_task(hold(pacer, Priority.P0, started, release))
        await started.wait()
        assert await ask(pacer, priority) is False
        release.set()
        await holder

    await bounded(scenario())


async def test_p2_vence_a_p4_aunque_el_cerrojo_este_ocupado() -> None:
    async def scenario() -> None:
        pacer = rich_pacer()
        started, release = asyncio.Event(), asyncio.Event()
        holder = asyncio.create_task(hold(pacer, Priority.P4, started, release))
        await started.wait()
        waiter = asyncio.create_task(ask(pacer, Priority.P2))
        await settle()
        release.set()
        assert await waiter is True
        await holder

    await bounded(scenario())


async def test_tope_agotado_da_false_sin_gastar_ficha() -> None:
    async def scenario() -> None:
        pacer = rich_pacer(lock_wait_seconds=0.01)
        started, release = asyncio.Event(), asyncio.Event()
        holder = asyncio.create_task(hold(pacer, Priority.P4, started, release))
        await started.wait()
        before = (pacer._core._interactive.tokens, pacer._core._background.tokens)  # noqa: SLF001
        assert await ask(pacer, Priority.P0) is False
        after = (pacer._core._interactive.tokens, pacer._core._background.tokens)  # noqa: SLF001
        assert after[0] == pytest.approx(before[0]) and after[1] <= before[1]  # el P4 ya había gastado la suya
        assert pacer._high_waiting == 0  # noqa: SLF001
        release.set()
        await holder
        assert not pacer._lock.locked()  # noqa: SLF001

    await bounded(scenario())


async def test_cancelar_mientras_espera_deja_el_contador_y_el_cerrojo_coherentes() -> None:
    async def scenario() -> None:
        pacer = rich_pacer()
        started, release = asyncio.Event(), asyncio.Event()
        holder = asyncio.create_task(hold(pacer, Priority.P4, started, release))
        await started.wait()
        waiter = asyncio.create_task(ask(pacer, Priority.P0))
        await settle()
        assert pacer._high_waiting == 1  # noqa: SLF001
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert pacer._high_waiting == 0  # noqa: SLF001
        release.set()
        await holder
        assert not pacer._lock.locked()  # noqa: SLF001
        assert await ask(pacer, Priority.P4) is True  # ya nadie de alta prioridad bloquea a los bajos

    await bounded(scenario())
