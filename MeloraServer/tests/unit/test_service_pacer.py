"""Limitador por servicio: espacia peticiones y respeta un aplazamiento con tope."""

from __future__ import annotations

import asyncio

from melora.platform.service_pacer import ServicePacer


class _FakeTime:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _pacer(fake: _FakeTime, **kwargs: float) -> ServicePacer:
    return ServicePacer(clock=fake.clock, sleep=fake.sleep, **kwargs)


async def test_la_primera_peticion_no_espera() -> None:
    fake = _FakeTime()
    await _pacer(fake).wait_turn()
    assert fake.sleeps == []


async def test_dos_peticiones_seguidas_se_espacian_un_segundo() -> None:
    fake = _FakeTime()
    pacer = _pacer(fake)
    await pacer.wait_turn()
    await pacer.wait_turn()
    assert fake.sleeps == [1.0]


async def test_si_ya_paso_el_intervalo_no_espera() -> None:
    fake = _FakeTime()
    pacer = _pacer(fake)
    await pacer.wait_turn()
    fake.now += 5.0
    await pacer.wait_turn()
    assert fake.sleeps == []


async def test_varias_corrutinas_a_la_vez_quedan_espaciadas() -> None:
    fake = _FakeTime()
    pacer = _pacer(fake)
    await asyncio.gather(*(pacer.wait_turn() for _ in range(4)))
    assert fake.sleeps == [1.0, 1.0, 1.0]


async def test_un_defer_llegado_mientras_duerme_alarga_la_espera() -> None:
    fake = _FakeTime()
    pacer = _pacer(fake)
    await pacer.wait_turn()  # siguiente hueco en now + 1

    original_sleep = fake.sleep
    deferred = False

    async def sleep_then_defer(seconds: float) -> None:
        nonlocal deferred
        await original_sleep(seconds)
        if not deferred:
            deferred = True
            pacer.defer(30.0)

    pacer._sleep = sleep_then_defer  # type: ignore[method-assign]
    start = fake.now
    await pacer.wait_turn()
    assert fake.now - start >= 30.0
    assert len(fake.sleeps) == 2


async def test_defer_aplaza_la_siguiente_peticion() -> None:
    fake = _FakeTime()
    pacer = _pacer(fake)
    pacer.defer(30.0)
    await pacer.wait_turn()
    assert fake.sleeps == [30.0]


async def test_defer_tiene_tope() -> None:
    fake = _FakeTime()
    pacer = _pacer(fake, max_deferral_seconds=60.0)
    pacer.defer(86_400.0)
    await pacer.wait_turn()
    assert fake.sleeps == [60.0]


async def test_un_defer_corto_no_adelanta_uno_largo() -> None:
    fake = _FakeTime()
    pacer = _pacer(fake)
    pacer.defer(30.0)
    pacer.defer(2.0)
    await pacer.wait_turn()
    assert fake.sleeps == [30.0]


async def test_defer_negativo_no_adelanta_nada() -> None:
    fake = _FakeTime()
    pacer = _pacer(fake)
    await pacer.wait_turn()
    pacer.defer(-10.0)
    await pacer.wait_turn()
    assert fake.sleeps == [1.0]
