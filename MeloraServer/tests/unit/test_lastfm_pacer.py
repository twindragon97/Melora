"""M23a S4: reparto 20/80, umbrales de fondo y AIMD del pacer, sin base de datos ni reloj real.

El SQL de `PostgresPacerStore` (incrementos atómicos) lo prueba la integración.
"""

from __future__ import annotations

import pytest

from melora.lastfm.pacer import (
    LastFmPacer,
    PacerCore,
    PacerSettings,
    Priority,
    rate_after_rate_limit,
    rate_after_successes,
)

SETTINGS = PacerSettings()


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def core_with(clock: Clock) -> PacerCore:
    return PacerCore(SETTINGS, clock)


def test_las_cubetas_arrancan_vacias() -> None:
    core = core_with(Clock())
    assert not any(core.try_acquire(p, 1.0) for p in Priority)


def test_la_interactiva_se_llena_a_un_quinto_y_el_fondo_a_cuatro_quintos() -> None:
    clock = Clock()
    core = core_with(clock)
    clock.now += 5  # r = 1: interactiva 1,0 ficha; fondo 4,0 (tope)
    assert core.try_acquire(Priority.P0, 1.0)  # interactiva
    # La de fondo sigue entera: P5 (umbral 4) todavía puede.
    assert core.try_acquire(Priority.P5, 1.0)


def test_umbrales_de_fondo_p2_1_p3_2_p4_3_p5_4() -> None:
    for priority, needed in [(Priority.P2, 1), (Priority.P3, 2), (Priority.P4, 3), (Priority.P5, 4)]:
        clock = Clock()
        core = core_with(clock)
        clock.now += (needed - 0.01) / 0.8
        assert not core.try_acquire(priority, 1.0), priority
        clock.now += 0.02 / 0.8
        assert core.try_acquire(priority, 1.0), priority


def test_p4_no_gasta_la_interactiva() -> None:
    clock = Clock()
    core = core_with(clock)
    clock.now += 2.0  # interactiva 0,4; fondo 1,6: P4 (umbral 3) no puede
    assert not core.try_acquire(Priority.P4, 1.0)
    clock.now += 3.0  # interactiva 1,0; fondo 4,0
    # Se vacía el fondo con P2; P4 no puede tirar de la interactiva aunque tenga una ficha.
    for _ in range(4):
        assert core.try_acquire(Priority.P2, 1.0)
    assert not core.try_acquire(Priority.P2, 1.0)
    assert not core.try_acquire(Priority.P4, 1.0)
    assert core.try_acquire(Priority.P0, 1.0)  # la interactiva seguía entera


def test_p0_cae_a_la_de_fondo_cuando_la_interactiva_se_vacia() -> None:
    clock = Clock()
    core = core_with(clock)
    clock.now += 5.0  # interactiva 1,0; fondo 4,0
    assert core.try_acquire(Priority.P0, 1.0)  # interactiva a 0
    assert core.try_acquire(Priority.P1, 1.0)  # cae al fondo
    for _ in range(3):
        assert core.try_acquire(Priority.P0, 1.0)
    assert not core.try_acquire(Priority.P0, 1.0)


def test_la_capacidad_es_un_tope() -> None:
    clock = Clock()
    core = core_with(clock)
    clock.now += 10_000.0
    granted = sum(core.try_acquire(Priority.P0, 1.0) for _ in range(20))
    assert granted == 2 + 4  # capacidad interactiva + de fondo


def test_el_reloj_que_retrocede_no_resta_fichas() -> None:
    clock = Clock()
    core = core_with(clock)
    clock.now += 5.0
    assert core.try_acquire(Priority.P2, 1.0)  # fondo 4 -> 3
    clock.now -= 100.0
    assert not core.try_acquire(Priority.P5, 1.0)  # no se regalaron fichas (3 < 4)
    assert core.try_acquire(Priority.P4, 1.0)  # ni se restaron: siguen las 3


def test_una_tasa_mayor_llena_mas_deprisa() -> None:
    clock = Clock()
    core = core_with(clock)
    clock.now += 1.0
    assert not core.try_acquire(Priority.P3, 1.0)  # fondo 0,8 (P3 exige 2)
    clock.now += 1.0
    assert core.try_acquire(Priority.P3, 2.0)  # 0,8 + 1,6 = 2,4


def test_aimd_suma_cada_300_exitos_con_techo() -> None:
    assert rate_after_successes(1.0, 0, 299, SETTINGS) == (1.0, 299)
    rate, streak = rate_after_successes(1.0, 299, 1, SETTINGS)
    assert (rate, streak) == (pytest.approx(1.05), 0)
    assert rate_after_successes(1.0, 0, 600, SETTINGS)[0] == pytest.approx(1.1)
    assert rate_after_successes(1.98, 0, 900, SETTINGS) == (2.0, 0)
    assert rate_after_successes(2.0, 0, 300, SETTINGS)[0] == 2.0


def test_aimd_un_29_divide_con_suelo_y_reinicia_la_racha() -> None:
    assert rate_after_rate_limit(1.0, SETTINGS) == (0.5, 0)
    assert rate_after_rate_limit(0.3, SETTINGS) == (0.2, 0)
    assert rate_after_rate_limit(0.2, SETTINGS) == (0.2, 0)


def test_la_racha_se_reinicia_tras_un_29_y_hay_que_volver_a_sumar_300() -> None:
    rate, streak = rate_after_successes(1.0, 0, 250, SETTINGS)
    rate, streak = rate_after_rate_limit(rate, SETTINGS)
    rate, streak = rate_after_successes(rate, streak, 100, SETTINGS)
    assert (rate, streak) == (0.5, 100)


class FakeStore:
    def __init__(self, rate: float = 1.0) -> None:
        self.rate = rate
        self.successes: list[int] = []
        self.rate_limits = 0

    async def read_rate(self) -> float:
        return self.rate

    async def record_successes(self, count: int, settings: PacerSettings) -> None:
        self.successes.append(count)

    async def record_rate_limit(self, settings: PacerSettings) -> None:
        self.rate_limits += 1


async def test_el_pacer_no_espera_y_una_peticion_cada_vez() -> None:
    clock = Clock()
    pacer = LastFmPacer(FakeStore(), SETTINGS, clock)
    clock.now += 5.0
    async with pacer.permit(Priority.P0) as first:
        assert first
        async with pacer.permit(Priority.P0) as second:
            assert not second  # cerrojo ocupado: cede el turno sin esperar
    async with pacer.permit(Priority.P0) as third:
        assert third  # el cerrojo se soltó


async def test_el_pacer_lee_la_tasa_del_store_en_cada_permiso() -> None:
    clock = Clock()
    store = FakeStore(rate=1.0)
    pacer = LastFmPacer(store, SETTINGS, clock)
    clock.now += 1.0
    async with pacer.permit(Priority.P2) as granted:
        assert not granted  # 0,8 fichas
    store.rate = 2.0
    clock.now += 1.0
    async with pacer.permit(Priority.P2) as granted:
        assert granted  # 0,8 + 1,6


async def test_el_pacer_delega_la_contabilidad_en_el_store() -> None:
    store = FakeStore()
    pacer = LastFmPacer(store, SETTINGS)
    await pacer.record_successes(20)
    await pacer.record_rate_limit()
    assert store.successes == [20]
    assert store.rate_limits == 1


def test_un_29_abre_el_disyuntor_y_baja_la_tasa_en_una_sola_sentencia() -> None:
    from melora.lastfm.gate_store import _RECORD_RATE_LIMIT

    sql = _RECORD_RATE_LIMIT.text
    assert "rate_limited_until" in sql and "rate_per_second" in sql and "success_streak = 0" in sql
