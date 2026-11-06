"""R-sA4/R-sA5/R-sG5: la regla única de «radio on_demand vencida y pedida» y su efecto en el turno."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from melora.personalization.batch_plan import PlannedMix, seeded_ref
from melora.personalization.generation_state_store import DEMAND_FILLING, DEMAND_INITIAL, DEMAND_NONE
from melora.personalization.mix_models import MixPresentation
from melora.personalization.radio_on_demand import RADIO_ON_DEMAND_MIN_PUBLISH, radio_regeneration_requested
from melora.personalization.turn_logic import OP_APPEND, OP_REGENERATION, publish_actions
from melora.personalization.turn_queue import MixProgress, is_settled

_NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
_GENERATED = _NOW - timedelta(hours=30)
_REF = seeded_ref("radio", "on_demand", "seed")


def _rule(*, requested_after: timedelta, items: int, filling: bool) -> bool:
    return radio_regeneration_requested(
        next_due_at=_GENERATED + timedelta(hours=24),
        generated_at=_GENERATED,
        last_requested_at=_GENERATED + requested_after,
        item_count=items,
        is_filling=filling,
    )


@pytest.mark.parametrize(
    ("requested_after", "items", "filling", "expected"),
    [
        (timedelta(hours=25), 50, False, True),  # pedida pasado el plazo
        (timedelta(hours=23), 50, False, False),  # pedida cuando aún estaba fresca
        (timedelta(0), 50, False, False),  # sin petición posterior a la generación
        (timedelta(hours=1), 0, False, True),  # cerrada sin material y pedida dentro de las 24 h
        (timedelta(hours=1), 0, True, False),  # vacía pero aún llenándose
        (timedelta(0), 0, False, False),  # cerrada sin material, sin petición nueva
    ],
)
def test_regla_unica_de_radio_vencida_y_pedida(
    requested_after: timedelta, items: int, filling: bool, expected: bool
) -> None:
    assert _rule(requested_after=requested_after, items=items, filling=filling) is expected


def _requested_state(*, requested: bool) -> MixProgress:
    return MixProgress(
        published=True, filled=0, due_at=_GENERATED, full=True, regeneration_requested=requested
    )


def _planned(tracks: int):
    presentation = MixPresentation(title="Seed Radio", seed_kind="artist", seed_name="Seed")
    mix = PlannedMix(ref=_REF, candidates=(), presentation=presentation)
    return [mix], {_REF: tuple(uuid.uuid4() for _ in range(tracks))}


@pytest.mark.parametrize("demand", [DEMAND_INITIAL, DEMAND_FILLING])
def test_la_radio_pedida_se_regenera_con_cualquier_demanda_salvo_none(demand: str) -> None:
    planned, tracks = _planned(RADIO_ON_DEMAND_MIN_PUBLISH)
    actions = publish_actions(planned, tracks, {_REF: _requested_state(requested=True)}, demand, _NOW)
    assert [a.op for a in actions] == [OP_REGENERATION]


def test_la_radio_no_pedida_sigue_rellenandose_por_el_final() -> None:
    planned, tracks = _planned(RADIO_ON_DEMAND_MIN_PUBLISH)
    state = MixProgress(published=True, filled=10, due_at=_NOW + timedelta(days=999), full=False)
    actions = publish_actions(planned, tracks, {_REF: state}, DEMAND_INITIAL, _NOW)
    assert [a.op for a in actions] == [OP_APPEND]


def test_la_radio_pedida_no_esta_asentada_salvo_sin_demanda() -> None:
    state = _requested_state(requested=True)
    assert is_settled(state, DEMAND_INITIAL, _NOW) is False
    assert is_settled(state, DEMAND_NONE, _NOW) is True
