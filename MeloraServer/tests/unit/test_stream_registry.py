"""M19 S9b: límites de streams y su orden exacto (sin HTTP ni base)."""

from __future__ import annotations

import uuid

import pytest

from melora.realtime.stream_registry import EventStreamUnavailableError, StreamRegistry

USER = uuid.UUID(int=1)
OTHER_USER = uuid.UUID(int=2)


def _session(n: int) -> uuid.UUID:
    return uuid.UUID(int=100 + n)


async def test_el_nuevo_de_la_misma_sesion_desplaza_al_viejo_sin_503() -> None:
    registry = StreamRegistry(max_per_user=2)
    old = registry.admit(_session(1), USER)

    new = registry.admit(_session(1), USER)

    assert old.superseded.is_set()
    assert not new.superseded.is_set()
    # El desplazado sigue siendo una conexión viva hasta que termina de verdad.
    assert len(registry) == 2


async def test_el_desplazado_que_no_termina_sigue_contando_y_acumular_desplazados_acaba_en_503() -> None:
    """R13-M2: un cliente que no lee y se desplaza una y otra vez no acumula sin tope."""
    registry = StreamRegistry(max_per_user=4)
    tickets = [registry.admit(_session(1), USER) for _ in range(5)]

    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(1), USER)

    # Nunca más de 4 + 1 conexiones vivas: la actual y las 4 desplazadas pendientes.
    assert len(registry) == 5
    assert [t.superseded.is_set() for t in tickets] == [True, True, True, True, False]


async def test_con_cuatro_conexiones_vivas_la_reconexion_de_la_sesion_desplaza_y_no_recibe_503() -> None:
    registry = StreamRegistry(max_per_user=4)
    tickets = [registry.admit(_session(n), USER) for n in range(4)]

    new = registry.admit(_session(0), USER)

    assert tickets[0].superseded.is_set()
    assert not new.superseded.is_set()
    assert len(registry) == 5


async def test_cuando_un_desplazado_termina_de_verdad_vuelve_a_caber() -> None:
    registry = StreamRegistry(max_per_user=4)
    tickets = [registry.admit(_session(1), USER) for _ in range(5)]

    tickets[0].release()

    registry.admit(_session(1), USER)


async def test_usuario_con_cuatro_sesiones_recibe_503_en_una_quinta() -> None:
    registry = StreamRegistry(max_per_user=4)
    tickets = [registry.admit(_session(n), USER) for n in range(4)]

    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(9), USER)
    assert not any(t.superseded.is_set() for t in tickets)


async def test_un_503_no_desplaza_al_viejo_de_la_misma_sesion() -> None:
    registry = StreamRegistry(max_per_user=1, max_per_process=100)
    registry.admit(_session(1), USER)
    current = registry.admit(_session(1), USER)  # el primero queda desplazado y pendiente

    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(1), USER)
    assert not current.superseded.is_set()
    assert len(registry) == 2


async def test_con_cuatro_sesiones_la_primera_reconexion_cabe_y_la_segunda_recibe_503_sin_desplazar() -> None:
    registry = StreamRegistry(max_per_user=4, max_per_process=100)
    tickets = [registry.admit(_session(n), USER) for n in range(4)]

    registry.admit(_session(0), USER)  # no cuenta la actual de s0: quedan 5 vivas
    assert len(registry) == 5

    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(1), USER)
    assert not tickets[1].superseded.is_set()
    assert len(registry) == 5


async def test_el_limite_por_proceso_cuenta_a_todos_los_usuarios_y_a_los_desplazados() -> None:
    registry = StreamRegistry(max_per_user=4, max_per_process=2)
    registry.admit(_session(1), USER)
    registry.admit(_session(2), OTHER_USER)

    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(3), uuid.UUID(int=3))

    registry.admit(_session(1), USER)  # desplaza a la suya: cabe
    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(1), USER)  # el desplazado pendiente sí cuenta


async def test_liberar_el_viejo_desplazado_no_quita_el_sitio_del_nuevo() -> None:
    registry = StreamRegistry()
    old = registry.admit(_session(1), USER)
    registry.admit(_session(1), USER)

    old.release()
    old.release()

    assert len(registry) == 1


async def test_liberar_deja_sitio() -> None:
    registry = StreamRegistry(max_per_user=1)
    ticket = registry.admit(_session(1), USER)
    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(2), USER)

    ticket.release()

    registry.admit(_session(2), USER)
