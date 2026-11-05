"""M23b S3b-2: `wanted_tags_for` sin la bandera o sin demanda no lee nada más que el estado."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from melora.personalization.generation_state_store import DEMAND_NONE, GenerationState
from melora.personalization.tag_demand import wanted_tags_for

USER = uuid.uuid4()


class Boom:
    """Cualquier uso falla: demuestra que no se leyó."""

    def __getattr__(self, name: str):  # noqa: ANN204
        raise AssertionError(f"no debía leerse: {name}")


class State:
    def __init__(self, state: GenerationState) -> None:
        self._state = state

    async def read_state(self, user_id):  # noqa: ANN001, ANN201
        return self._state


#: Sin la bandera sí se lee: las etiquetas del Genre mix se piden con cualquier demanda (M23c S5).
@pytest.mark.parametrize("state", [GenerationState(DEMAND_NONE, 0, True), GenerationState(DEMAND_NONE, 0, False)])
def test_sin_demanda_no_se_lee_nada_mas(state: GenerationState) -> None:
    result = asyncio.run(
        wanted_tags_for(
            USER, state_store=State(state), profile_store=Boom(), snapshot_store=Boom(),
            memory_store=Boom(), tag_store=Boom()
        )
    )
    assert result == ()
