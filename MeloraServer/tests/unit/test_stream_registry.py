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
    registry = StreamRegistry(max_per_user=1)
    old = registry.admit(_session(1), USER)

    new = registry.admit(_session(1), USER)

    assert old.superseded.is_set()
    assert not new.superseded.is_set()
    assert len(registry) == 1


async def test_usuario_con_cuatro_sesiones_desplaza_en_una_y_recibe_503_en_una_quinta() -> None:
    registry = StreamRegistry(max_per_user=4)
    tickets = [registry.admit(_session(n), USER) for n in range(4)]

    registry.admit(_session(0), USER)  # misma sesión: desplaza, no 503
    assert tickets[0].superseded.is_set()
    assert len(registry) == 4

    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(9), USER)  # quinta sesión
    assert not any(t.superseded.is_set() for t in tickets[1:])


async def test_un_503_no_desplaza_al_viejo_de_la_misma_sesion() -> None:
    registry = StreamRegistry(max_per_user=100, max_per_process=2)
    registry.admit(_session(1), USER)
    registry.admit(_session(2), OTHER_USER)

    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(3), USER)


async def test_el_limite_por_proceso_cuenta_a_todos_los_usuarios() -> None:
    registry = StreamRegistry(max_per_user=4, max_per_process=2)
    registry.admit(_session(1), USER)
    registry.admit(_session(2), OTHER_USER)

    with pytest.raises(EventStreamUnavailableError):
        registry.admit(_session(3), uuid.UUID(int=3))

    registry.admit(_session(1), USER)  # desplazar no necesita sitio nuevo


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
