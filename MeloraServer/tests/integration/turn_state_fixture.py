"""Fixture para las pruebas que publican con la guarda del turno de generación.

Importarla en el módulo (`# noqa: F401`) la aplica a todas sus pruebas: cada usuario de `e.user()` nace con su fila de
`mix_generation_state`, que es lo que compara la época. Va aparte para que no afecte a las pruebas que necesitan al
usuario sin esa fila (el barrido de arranque, la orden de generación).
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def with_turn_state(e) -> None:
    e.with_turn_state = True
