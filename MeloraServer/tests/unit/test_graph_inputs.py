from __future__ import annotations

from datetime import UTC, datetime

import pytest

from melora.lastfm.gate import GateState, StopReason
from melora.personalization.graph_provider_access import (
    ARTIST_TOP_TRACKS,
    GRAPH_CAPABILITIES,
    LASTFM,
    LISTENBRAINZ,
    SIMILAR_ARTISTS,
    TAG_TRACKS,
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
    access = graph_provider_access(
        graph_inputs(gate, lastfm_key_configured=key_configured, listenbrainz_token_configured=False)
    )
    for capability in GRAPH_CAPABILITIES:
        assert LASTFM not in access.readable[capability]
        assert LISTENBRAINZ in access.readable[capability]


def test_graph_inputs_enciende_el_lector_de_listenbrainz() -> None:
    inputs = graph_inputs(_gate(), lastfm_key_configured=True, listenbrainz_token_configured=False)
    assert inputs.listenbrainz_reader_enabled is True
    access = graph_provider_access(inputs)
    for capability in GRAPH_CAPABILITIES:
        listenbrainz_asked = LISTENBRAINZ in access.fetchable[capability]
        assert listenbrainz_asked is (capability != ARTIST_TOP_TRACKS)


def test_el_token_abre_las_pistas_por_artista_de_listenbrainz() -> None:
    inputs = graph_inputs(_gate(), lastfm_key_configured=False, listenbrainz_token_configured=True)
    assert inputs.listenbrainz_token_configured is True
    access = graph_provider_access(inputs)
    assert access.fetchable[ARTIST_TOP_TRACKS] == (LISTENBRAINZ,)


def test_una_capacidad_en_fallo_no_se_pide_pero_se_sigue_leyendo() -> None:
    inputs = graph_inputs(
        _gate(),
        lastfm_key_configured=False,
        listenbrainz_token_configured=True,
        listenbrainz_failing_capabilities=frozenset({TAG_TRACKS}),
    )
    access = graph_provider_access(inputs)
    assert access.fetchable[TAG_TRACKS] == ()
    assert access.readable[TAG_TRACKS] == (LISTENBRAINZ,)
    assert access.fetchable[SIMILAR_ARTISTS] == (LISTENBRAINZ,)


def test_puerta_limpia_y_clave_leen_los_dos_proveedores() -> None:
    access = graph_provider_access(
        graph_inputs(_gate(), lastfm_key_configured=True, listenbrainz_token_configured=False)
    )
    for capability in GRAPH_CAPABILITIES:
        assert LASTFM in access.readable[capability]
        assert LISTENBRAINZ in access.readable[capability]
