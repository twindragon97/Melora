from __future__ import annotations

from datetime import UTC, datetime

import pytest

from melora.lastfm.gate import GateState, StopReason
from melora.personalization.graph_provider_access import (
    GRAPH_CAPABILITIES,
    LASTFM,
    LISTENBRAINZ,
    graph_inputs,
    graph_provider_access,
)

_NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _gate(**overrides: object) -> GateState:
    base: dict[str, object] = {
        "stop_reason": None,
        "rate_limited_until": None,
        "consecutive_rate_limits": 0,
    }
    base.update(overrides)
    return GateState(**base)  # type: ignore[arg-type]


def _reason() -> StopReason:
    return next(iter(StopReason))


@pytest.mark.parametrize(
    ("gate", "key_configured"),
    [
        (_gate(pro_required_since=_NOW), True),
        (_gate(stop_reason=_reason()), True),
        (_gate(), False),
    ],
    ids=["pro_requerido", "parada", "sin_clave"],
)
def test_lastfm_no_se_lee_si_la_puerta_o_la_clave_lo_impiden(gate: GateState, key_configured: bool) -> None:
    access = graph_provider_access(graph_inputs(gate, lastfm_key_configured=key_configured))
    for capability in GRAPH_CAPABILITIES:
        assert LASTFM not in access.readable[capability]
        assert LISTENBRAINZ in access.readable[capability]


def test_graph_inputs_deja_listenbrainz_sin_lector() -> None:
    inputs = graph_inputs(_gate(), lastfm_key_configured=True)
    assert inputs.listenbrainz_reader_enabled is False
    access = graph_provider_access(inputs)
    for capability in GRAPH_CAPABILITIES:
        assert access.fetchable[capability] == (LASTFM,)


def test_puerta_limpia_y_clave_leen_los_dos_proveedores() -> None:
    access = graph_provider_access(graph_inputs(_gate(), lastfm_key_configured=True))
    for capability in GRAPH_CAPABILITIES:
        assert LASTFM in access.readable[capability]
        assert LISTENBRAINZ in access.readable[capability]
